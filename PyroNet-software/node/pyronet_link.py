"""PyroNet hardware link: the Watchtower node talks MQTT directly to the ESP32 central node, the
field camera and the PC fire CNN, so the Watchtower is the only screen needed.

What it does
  - keeps state['field'] up to date for the response team and the technicians: central node
    (LoRa, SIM800L, uplink, weather, spread), every field node (level, scores, cues, T/RH/VPD,
    pressure, MQ gases, flame, link LoRa/Wi-Fi, RSSI, losses, history), camera, fire CNN
  - turns field frames into the Watchtower's radio packets (heartbeat on every frame, an event when a
    node rises to SUSPECTED or FIRE) with the cues voc, co, flame, hot, plume, cnn
  - keeps the latest camera image in memory (served on /cam/<ID>.jpg to signed-in screens) and puts
    the first image after a suspicion on the alert as its camera thumbnail
  - sends the technicians' commands to the central node (pyronet/cmd/...)

Needs paho-mqtt (pip install paho-mqtt). Without it the node runs as before, with no hardware link.
"""
import json
import threading
import time

try:
    import paho.mqtt.client as mqtt
except ImportError:            # optional: the Watchtower still runs without the hardware link
    mqtt = None

HISTORY = 120                  # points kept per field node (about 10 min at one frame per 5 s)
CAM_NODE = 1                   # the field node carrying the FIELD camera
DANGER_LEVEL = {'LOW': 0, 'MODERATE': 0, 'HIGH': 1, 'VERY HIGH': 2, 'EXTREME': 2}
COMMANDS = {
    # command: (MQTT topic, who may send it: 'ops' = response team and technicians, 'tech' = technicians)
    'camwake': ('pyronet/cmd/camwake', 'ops'),
    'buzzer_off': ('pyronet/cmd/buzzer', 'ops'),
    'recal': ('pyronet/cmd/recal', 'tech'),
    'weather': ('pyronet/cmd/weather', 'tech'),
    'smstest': ('pyronet/cmd/smstest', 'tech'),
    'numbers': ('pyronet/cmd/numbers', 'tech'),
    'buzzer_test': ('pyronet/cmd/buzzer', 'tech'),
}


def now():
    return int(time.time() * 1000)


class FieldLink:
    def __init__(self, node, broker='127.0.0.1', port=1883, mapping=None):
        self.node, self.broker, self.port = node, broker, port
        self.map = mapping or {1: 'N07'}            # PyroNet node id -> Watchtower sensor id
        self.images = {}                            # camera id -> (jpeg bytes, ms)
        self.stills = {}                            # alert id -> jpeg bytes (the alert's camera thumbnail)
        self.still_fire = set()                     # alerts whose still is an image the fire CNN flagged
        self.levels = {}                            # last level per PyroNet node (for the event edge)
        self.loop, self.wake = None, None
        self.c = None
        self.log = None                             # sensor_log.SensorLog: full sensor history (set by node.py)
        f = node.S.setdefault('field', {})
        f.update(link={'status': 'off' if mqtt is None else 'connecting', 'broker': '%s:%d' % (broker, port)})
        f.setdefault('central', None)
        f.setdefault('nodes', [])
        f.setdefault('camera', {'id': 'FIELD', 'awake': False, 'online': False, 'ip': None, 'img': None, 'bytes': 0})
        f.setdefault('vision', {'online': False})
        f.setdefault('cmds', [])
        f['map'] = {str(k): v for k, v in self.map.items()}

    # ---------- MQTT thread -> asyncio loop ----------
    def start(self, loop, wake):
        """wake(): asks node.py to push the changes to the screens."""
        self.loop, self.wake = loop, wake
        if mqtt is None:
            print('Hardware link OFF: pip install paho-mqtt', flush=True)
            return
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='pyronet-watchtower')
        self.c.on_connect = self._on_connect
        self.c.on_disconnect = lambda c, u, f, rc, p=None: self._post(self._status, 'lost')
        self.c.on_message = lambda c, u, m: self._post(self.handle, m.topic, bytes(m.payload))
        self.c.reconnect_delay_set(1, 10)

        def run():
            while True:
                try:
                    self.c.connect(self.broker, self.port, 30)
                    break
                except OSError:
                    self._post(self._status, 'lost')
                    time.sleep(3)
            self.c.loop_forever(retry_first_connection=True)
        threading.Thread(target=run, daemon=True, name='mqtt').start()
        print('Hardware link: MQTT %s:%d, PyroNet nodes %s' % (self.broker, self.port,
              ', '.join('%s -> %s' % kv for kv in self.map.items())), flush=True)

    def _post(self, fn, *a):
        self.loop.call_soon_threadsafe(self._run, fn, a)

    def _run(self, fn, a):
        try:
            fn(*a)
        except Exception as e:          # one bad message must not stop the link
            print('field link error:', repr(e), flush=True)
        self.wake()

    def _on_connect(self, c, u, flags, rc, props=None):
        if rc != 0:
            self._post(self._status, 'lost')
            return
        for t in ('pyronet/central/status', 'pyronet/node/+/frame', 'pyronet/node/+/alert', 'pyronet/cam/+/status',
                  'pyronet/cam/+/jpg', 'pyronet/vision/+', 'pyronet/pc/vision'):
            c.subscribe(t)
        self._post(self._status, 'ok')

    def _status(self, st):
        F = self.node.S['field']
        if F['link']['status'] != st:
            F['link']['status'] = st
            self.node.dirty = True

    # ---------- messages ----------
    def handle(self, topic, payload):
        S, F, t = self.node.S, self.node.S['field'], now()
        part = topic.split('/')
        if topic.endswith('/jpg'):
            cam = part[2]
            self.images[cam] = (payload, t)
            F['camera'].update(img=t, bytes=len(payload), awake=True, online=True)
            self.attach_still(payload)
            self.node.dirty = True
            return
        try:
            d = json.loads(payload)
        except ValueError:
            return
        if topic == 'pyronet/central/status':
            d['ts'] = t
            F['central'] = d
            if d.get('online'):
                w = S['weather']
                w.update(fwi=round(d.get('fwi', w['fwi'])), danger=DANGER_LEVEL.get(d.get('dangerClass'), w['danger']),
                         wind_kmh=round(d.get('windKmh', w['wind_kmh'])), wind_to=(int(d.get('windFrom', 0)) + 180) % 360)
        elif part[1] == 'node' and part[3] == 'frame':
            self.frame(int(part[2]), d, t)
        elif part[1] == 'node' and part[3] == 'alert':
            F['last_alert'] = dict(d, ts=t)
        elif part[1] == 'cam' and part[3] == 'status':
            F['camera'].update(awake=bool(d.get('awake')), online=d.get('online', True) is not False and bool(d.get('awake')),
                               ip=d.get('ip'), sensor=d.get('camera'))
        elif topic == 'pyronet/pc/vision':
            F['vision'].update(online=bool(d.get('online')), model=d.get('model'), threshold=d.get('threshold'))
        elif part[1] == 'vision':
            F['vision'].update(p=d.get('p'), fire=bool(d.get('fire')), ts=d.get('ts', 0) * 1000, threshold=d.get('threshold'), online=True)
            if d.get('fire'):
                self.add_cnn_cue(round(100 * d.get('p', 0)))
                self.fire_still(part[2])
        self.node.dirty = True

    def frame(self, nid, f, t):
        F = self.node.S['field']
        wid = self.map.get(nid)
        rec = next((x for x in F['nodes'] if x['id'] == nid), None)
        if not rec:
            rec = {'id': nid, 'wid': wid, 'hist': []}
            F['nodes'].append(rec)
            F['nodes'].sort(key=lambda x: x['id'])
        rec.update(wid=wid, ts=t, f=f)
        rec['hist'].append([t, f.get('S'), f.get('sNode'), f.get('t'), f.get('rh')])
        del rec['hist'][:-HISTORY]
        if self.log:
            self.log.add(nid, f, t)
        if nid == CAM_NODE:
            F['camera']['awake_flag'] = bool(f.get('camAwake'))
            if not f.get('camAwake') and t - (F['camera'].get('img') or 0) > 15000:
                F['camera'].update(awake=False, online=False)
        if not wid:
            return
        # the Watchtower's radio packets
        hb = {'t': 'hb', 'node': wid, 'rssi': round(f.get('rssi') or 0), 'fw': 'pyronet ' + str(f.get('via', '')).lower(),
              'ir': 100 if (f.get('cues') or {}).get('flame') else 0}       # the Watchtower's readings: flame as 0/100
        for k, src in (('temp', 't'), ('rh', 'rh')):
            if isinstance(f.get(src), (int, float)):
                hb[k] = f[src]
        self.node.packet(hb)
        last = self.levels.get(nid, 0)
        lv = f.get('level', 0)
        self.levels[nid] = lv
        n = next((x for x in self.node.S['nodes'] if x['id'] == wid), None)
        if n is not None:
            n['field'] = {'level': lv, 'S': f.get('S'), 'via': f.get('via')}
        if lv < 2:
            return
        c = f.get('cues') or {}
        # 'score' is the node score: the Watchtower applies the event-score formula itself (danger, corroboration)
        ev = {'t': 'event', 'node': wid, 'score': f.get('sNode', 0), 'voc': bool(c.get('gas')), 'co': bool(c.get('co')),
              'flame': bool(c.get('flame')), 'hot': bool(c.get('heat'))}
        if c.get('cam'):
            ev['plume'] = f.get('camProb')
        v = F['vision']
        if v.get('fire') and t - v.get('ts', 0) < 30000 and F['camera'].get('awake'):
            ev['cnn'] = round(100 * v.get('p', 0))
        if self.strengthen(wid, ev, lv):           # an alert is already open: it gains the new evidence
            return
        # already handled by the team (confirmed: a fire is on the map; rejected minutes ago): no second alert
        S = self.node.S
        if any(x['node'] == wid and x['status'] == 'active' for x in S['fires']) or \
                any(x['node'] == wid and x['status'] in ('confirmed', 'rejected') and t - x['ts'] < 30 * 60000 for x in S['alerts']):
            return
        if last < 2 or (lv >= 3 and last < 3):
            for o in F['nodes']:
                if o['id'] != nid and o.get('wid') and (o.get('f') or {}).get('level', 0) >= 1 and t - o.get('ts', 0) < 120000:
                    ev['neighbour'] = o['wid']
            ev['thumbs'] = {'cam': None, 'ir': None}
            self.node.packet(ev)
            print('Field event %s: %s' % (wid, json.dumps(ev)), flush=True)

    # ---------- the alert's camera evidence ----------
    def cam_alert(self):
        wid = self.map.get(CAM_NODE)
        return next((a for a in self.node.S['alerts'] if a['node'] == wid and a['status'] == 'pending'), None)

    def attach_still(self, jpg):
        a = self.cam_alert()
        if a and not (a.get('thumbs') or {}).get('cam'):
            self.stills[a['id']] = jpg
            a['thumbs'] = {'cam': '/cam/still/%s.jpg' % a['id'], 'ir': None}

    def fire_still(self, cam):
        """The image the fire CNN flagged becomes the alert's picture (the first one may predate the fire)."""
        a, img = self.cam_alert(), self.images.get(cam)
        if a and img and a['id'] not in self.still_fire:
            self.stills[a['id']] = img[0]
            self.still_fire.add(a['id'])
            a['thumbs'] = {'cam': '/cam/still/%s.jpg?v=2' % a['id'], 'ir': None}

    def add_cnn_cue(self, p):
        a = self.cam_alert()
        if a and not any(c[0] == 'cue_cnn' for c in a['cues']):
            a['cues'].append(['cue_cnn', {'p': p}])
            self.rescore(a)

    def strengthen(self, wid, ev, lv):
        """Later frames of the same suspicion add their cues to the open alert and raise its score."""
        a = next((x for x in self.node.S['alerts'] if x['node'] == wid and x['status'] == 'pending' and not x.get('source')), None)
        if not a:
            return False
        names = {c[0] for c in a['cues']}
        for k in ('voc', 'co', 'flame', 'hot'):
            if ev.get(k) and 'cue_' + k not in names:
                a['cues'].append(['cue_' + k])
        if ev.get('plume') and 'cue_plume' not in names:
            a['cues'].append(['cue_plume', {'p': ev['plume']}])
        if ev.get('cnn') and 'cue_cnn' not in names:
            a['cues'].append(['cue_cnn', {'p': ev['cnn']}])
        a['node_score'] = max(a.get('node_score') or 0, ev.get('score') or 0)
        a['level_hw'] = lv
        self.rescore(a)
        return True

    def rescore(self, a):
        from core import HIGH_CONFIDENCE, ESCALATE_AFTER_S
        corr = len([c for c in a['cues'] if c[0] not in ('cue_danger', 'cue_drone', 'cue_note')]) >= 2
        a['corroborated'] = bool(a.get('corroborated') or corr)
        a['score'] = self.node.fusion(a['node_score'], a['fwi'], a['corroborated'])
        if a['score'] >= HIGH_CONFIDENCE and not a.get('escalate_at'):
            a['escalate_at'] = now() + ESCALATE_AFTER_S * 1000      # operator timer, then automatic confirmation
            self.node.drone_to(a)
        self.node.dirty = True

    # ---------- commands from the screens ----------
    def allowed(self, cmd, role, can_act):
        c = COMMANDS.get(cmd)
        if not c:
            return False
        return role == 'tech' or (c[1] == 'ops' and can_act)

    def command(self, cmd, arg, user):
        """Publishes one command; returns the answer for the screen."""
        if self.c is None or self.node.S['field']['link']['status'] != 'ok':
            return {'ok': False, 'error': 'no_link'}
        topic = COMMANDS[cmd][0]
        if cmd in ('camwake', 'recal'):
            payload = str(int(arg or CAM_NODE))
        elif cmd == 'weather':
            a = arg or {}
            try:
                payload = json.dumps({'fwi': float(a['fwi']), 'ffmc': float(a['ffmc']), 'ws': float(a['ws']),
                                      'wd': int(a['wd']) % 360, 'fuel': max(0, min(2, int(a['fuel'])))})
            except (KeyError, TypeError, ValueError):
                return {'ok': False, 'error': 'bad_value'}
        elif cmd == 'numbers':
            nums = [x.strip().replace(' ', '') for x in str(arg or '').replace(';', ',').split(',') if x.strip()]
            if len(nums) > 5 or any(not (x.lstrip('+').isdigit() and 8 <= len(x) <= 16) for x in nums):
                return {'ok': False, 'error': 'phone_bad'}
            payload = ','.join(nums)
        elif cmd == 'buzzer_off':
            payload = 'off'
        elif cmd == 'buzzer_test':
            payload = 'test'
        else:
            payload = '1'
        self.c.publish(topic, payload, qos=1)
        F = self.node.S['field']
        F['cmds'].insert(0, {'id': 'C%d' % now(), 'ts': now(), 'by': user, 'cmd': cmd, 'arg': payload if cmd != 'numbers' else len(payload.split(','))})
        del F['cmds'][12:]
        return {'ok': True}

    def image(self, cam):
        return self.images.get(cam)
