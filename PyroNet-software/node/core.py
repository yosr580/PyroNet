"""The central node's state and rules: a port of watchtower/demo.js to the README contract.

Everything here is plain data and plain functions, so the firmware team can follow it line by line.
Nothing in this file touches the network: node.py feeds it actions, radio packets and the clock,
and sends each session the view it returns.

Times are milliseconds since epoch. Positions are pixels of map/bargou.jpg (about 9.5 m each).
"""
import functools, json, math, os, time

from accounts import Accounts, ROLES, MIN_PASS, check_password, hash_password, temp_password

ESCALATE_AFTER_S = 90      # operator timer before automatic escalation (to agree with the response team)
HIGH_CONFIDENCE = 80       # fusion score needed for automatic escalation and for sending the drone
UPDATE_EVERY_S = 20        # confirmed-fire update period
SILENT_AFTER_S = 15 * 60   # a sensor is silent after 15 min without contact
MAX_CONTACTS, BURN_MAX_H, BURN_AHEAD_D, REPORT_EVERY_S = 5, 8, 14, 300
SAT_MAX_AGE = 24 * 3600_000
CLIP_BEFORE, CLIP_MIN, CLIP_MAX = 60_000, 300_000, 2 * 3600_000   # camera clip: 1 min before an alert, at least 5 min, at most 2 h
TM_STEP, TM_KEEP = 30_000, 240     # readings: one sample every 30 s, two hours kept
RAMP = 15_000                      # simulation: smoke reaches a box within about 15 s
METRICS = ('pm', 'co', 't', 'rh', 'ir', 'th', 'bat', 'rssi')
READ_KEYS = {'pm': 'pm', 'pm25': 'pm', 'co': 'co', 'temp': 't', 't': 't', 'rh': 'rh', 'ir': 'ir', 'therm': 'th', 'th': 'th'}
SAT_SCORE = {'high': 75, 'nominal': 55, 'low': 30}
TEST_STEPS = ['radio', 'sensor', 'central', 'sms', 'screen']
CAN_ACT = {'civil', 'ranger', 'municipal'}
RULES = {'confirm': 'act', 'reject': 'act', 'rank': 'act', 'approve': 'act', 'burn_decide': 'act',
         'fire_contain': 'act', 'fire_reopen': 'act', 'fire_out': 'act', 'chain_test': 'test',
         'burn_declare': 'own', 'burn_cancel': 'own', 'report': 'own', 'contact_self': 'own', 'contact_add': 'own', 'contact_remove': 'own',
         'user_create': 'admin', 'user_update': 'admin', 'user_reset': 'admin', 'password_change': 'self',
         'field_cmd': 'field'}
BURN_NO = {
    'danger': {'fr': "danger d'incendie trop élevé", 'ar': 'خطر الحرائق مرتفع جدًا'},
    'wind': {'fr': 'vent fort annoncé', 'ar': 'رياح قوية متوقعة'},
    'crews': {'fr': 'aucune équipe libre pour surveiller', 'ar': 'لا يوجد فريق متاح للمراقبة'},
}
ACC_ACTS = {'a_login', 'a_logout', 'a_locked', 'a_pass', 'a_user_new', 'a_user_edit', 'a_user_off', 'a_user_on', 'a_user_reset'}
FUEL_FR = {'grass': 'herbe', 'scrub': 'maquis', 'pine': 'pinède'}
FR_AT = ['au nord', 'au nord-est', "à l'est", 'au sud-est', 'au sud', 'au sud-ouest', "à l'ouest", 'au nord-ouest']
AR_AT = ['شمال', 'شمال شرق', 'شرق', 'جنوب شرق', 'جنوب', 'جنوب غرب', 'غرب', 'شمال غرب']


def now():
    return int(time.time() * 1000)


def jround(x, d=0):
    """Math.round as in JavaScript (halves go up), so both backends give the same numbers."""
    k = 10 ** d
    return math.floor(x * k + 0.5) / k if d else int(math.floor(x + 0.5))


# ---------- SMS encoding ----------
GSM = '@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !"#¤%&\'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà'
GSM_EXT = '^{}\\[~]|€'
GSM_FOLD = str.maketrans({'â': 'a', 'ê': 'e', 'î': 'i', 'ï': 'i', 'ô': 'o', 'û': 'u', 'ë': 'e', 'ç': 'c',
                          'À': 'A', 'Â': 'A', 'È': 'E', 'Ê': 'E', 'Î': 'I', 'Ï': 'I', 'Ô': 'O', 'Û': 'U'})


def sms_info(text):
    n = 0
    for c in text:
        if c in GSM:
            n += 1
        elif c in GSM_EXT:
            n += 2
        else:
            n = len(text.encode('utf-16-le')) // 2       # UCS-2 counts UTF-16 units, like JavaScript's length
            return {'enc': 'UCS-2', 'len': n, 'parts': 1 if n <= 70 else -(-n // 67)}
    return {'enc': 'GSM-7', 'len': n, 'parts': 1 if n <= 160 else -(-n // 153)}


def gsm_safe(text):
    """Basic phones: letters outside GSM-7 (ï, â, ç...) would switch the whole SMS to UCS-2."""
    return text.translate(GSM_FOLD)


# ---------- geometry ----------
def dist(a, b):
    return math.hypot(a['x'] - b['x'], a['y'] - b['y'])


def in_poly(p, poly):
    inside, j = False, len(poly) - 1
    for i in range(len(poly)):
        a, b = poly[i], poly[j]
        if (a[1] > p['y']) != (b[1] > p['y']) and p['x'] < (b[0] - a[0]) * (p['y'] - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
        j = i
    return inside


def poly_dist(p, poly):
    """Distance from a point to an outline, 0 inside."""
    if in_poly(p, poly):
        return 0
    best, j = float('inf'), len(poly) - 1
    for i in range(len(poly)):
        ax, ay, bx, by = poly[j][0], poly[j][1], poly[i][0], poly[i][1]
        dx, dy = bx - ax, by - ay
        u = max(0, min(1, ((p['x'] - ax) * dx + (p['y'] - ay) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(p['x'] - ax - u * dx, p['y'] - ay - u * dy))
        j = i
    return best


def poly_centre(poly):
    return {'x': sum(p[0] for p in poly) / len(poly), 'y': sum(p[1] for p in poly) / len(poly)}


def bearing(a, b):
    return (math.degrees(math.atan2(b['x'] - a['x'], -(b['y'] - a['y']))) + 360) % 360


def d8(deg):
    return jround((deg % 360) / 45) % 8


def hhmm(ts):
    return time.strftime('%H:%M', time.localtime(ts / 1000))


def dm(ts):
    return time.strftime('%d/%m', time.localtime(ts / 1000))


def by_id(lst, i):
    for x in lst or []:
        if x.get('id') == i:
            return x
    return None


def pick(o, keys):
    return {k: o[k] for k in keys if k in o}


def phone(s):
    """Tunisian mobiles: +216 and 8 digits; 8 digits alone or 00216 are accepted and rewritten."""
    import re
    p = re.sub(r'[\s.()-]', '', str(s or ''))
    if re.fullmatch(r'\d{8}', p):
        p = '+216' + p
    if re.fullmatch(r'00216\d{8}', p):
        p = '+' + p[2:]
    return p if re.fullmatch(r'\+216[2-9]\d{7}', p) else None


def clean(s, n):
    return ' '.join(str(s or '').split())[:n]


class Node:
    def __init__(self, folder, site_path, sim=False, fresh=False):
        self.folder = folder
        self.site = json.load(open(site_path, encoding='utf-8'))
        self.sim = sim
        self.acc = Accounts(folder)
        M = self.site['map']
        self.W, self.H, self.MPX = M['w'], M['h'], M['m_per_px']
        self.SAT_NEAR = 1500 / self.MPX
        self.OWNER_NEAR = 3000 / self.MPX
        self.OWNER_SEE = 6000 / self.MPX
        self.fire_defs = {k: v for k, v in self.site['fires'].items() if not k.startswith('_')}
        self.cam_defs = self.site.get('cameras') or []
        self.recorders = {}           # camera id -> camera.Recorder, set by node.py when a real camera is configured
        self.busy, self.fail_once = None, {}
        self.online = set()           # accounts with a screen connected now (set by node.py)
        self.dirty = True
        self.state_path = os.path.join(folder, 'state.json')
        self.audit_path = os.path.join(folder, 'audit.jsonl')
        self.firms_mtime = None
        self.link = None              # pyronet_link.FieldLink when the ESP32 hardware is linked over MQTT
        if fresh or not self.restore():
            self.S, self.seq = self.initial(), 1
            self.S['telemetry'] = self.telemetry_init(self.S['nodes'], now())
        self.cameras_from_site()
        self.refresh_accounts()

    # ---------- state ----------
    def make_node(self, d):
        c = ord(d['id'][2])
        return dict(d, level=1, battery=70 + (c * 7) % 28, rssi=-78 - (c * 5) % 30, lost=c % 4, fw='1.3.2', model='smoke-v4',
                    last=now() - 4000 - (c * 3137) % 40000)

    def cameras_from_site(self):
        """Cameras come from site.json at every start (the stream address stays on the node); their clips are kept."""
        old = {c['id']: c for c in self.S.get('cameras') or []}
        cams = []
        for d in self.cam_defs:
            c = pick(d, ['id', 'name', 'x', 'y', 'dir', 'fov', 'range_m', 'every_s', 'keep_h', 'clip_days'])
            c.update(zone=self.zone_near(d), sim=bool(self.sim or not d.get('url')), online=bool(self.sim or not d.get('url')),
                     last=None, rec=[], clips=(old.get(d['id']) or {}).get('clips') or [])
            cams.append(c)
        self.S['cameras'] = cams

    def in_view(self, cam, p):
        """Is this point inside the camera's field of view and range?"""
        d = (bearing(cam, p) - cam['dir'] + 540) % 360 - 180
        return abs(d) <= cam['fov'] / 2 and dist(cam, p) * self.MPX <= cam.get('range_m', 9000)

    def cam_clips(self, t):
        """One clip per alert (or per fire without an alert): from a minute before it until it is over,
        at least 5 minutes and at most 2 hours. The recorder stores frames for every clip that is open."""
        S, ch = self.S, False
        fires_by_alert = {f.get('alert'): f for f in S['fires'] if f.get('alert')}
        src = []
        for a in S['alerts']:
            f = fires_by_alert.get(a['id'])
            p = a if a.get('x') is not None else by_id(S['nodes'], a.get('node'))
            if not p:
                continue
            active = a['status'] in ('pending', 'planned_burn') or (f is not None and f['status'] == 'active')
            kind = 'fire' if f else 'burn' if a['status'] == 'planned_burn' else 'smoke'
            src.append(('V' + a['id'], a, p, active, kind, a.get('node')))
        for f in S['fires']:
            if not f.get('alert'):
                src.append(('V' + f['id'], f, f, f['status'] == 'active', 'fire', f.get('node')))
        for cam in S.get('cameras') or []:
            have = {c['id']: c for c in cam['clips']}
            for cid, o, p, active, kind, node in src:
                c = have.get(cid)
                if not c:
                    if not active or o['ts'] < t - 10 * 60_000:      # nothing to record for what ended long ago
                        continue
                    c = {'id': cid, 'src': o['id'], 'kind': kind, 'node': node, 'zone': o.get('zone'), 'x': p['x'], 'y': p['y'],
                         't0': o['ts'], 'from': o['ts'] - CLIP_BEFORE, 'to': None, 'view': self.in_view(cam, p)}
                    cam['clips'].insert(0, c)
                    ch = True
                if c['kind'] != kind and c['to'] is None:
                    c['kind'] = kind
                    ch = True
                if c['to'] is None and (not active or t - c['t0'] >= CLIP_MAX):
                    c['to'] = min(max(t, c['t0'] + CLIP_MIN), c['t0'] + CLIP_MAX)
                    ch = True
            keep = t - cam.get('clip_days', 30) * 86400_000
            n = len(cam['clips'])
            cam['clips'] = [c for c in cam['clips'] if (c['to'] or t) >= keep][:300]
            ch = ch or len(cam['clips']) != n
        return ch

    def cam_allowed(self, acc, cid):
        """May this account watch this camera? Response team and technician: yes; a landowner: if it covers their land."""
        cam = by_id(self.S.get('cameras') or [], cid)
        if not cam or not acc:
            return None
        if acc['role'] in CAN_ACT or acc['role'] == 'tech':
            return cam
        if acc['role'] == 'owner':
            return cam if self.owner_cam(acc, cam) else None
        return None

    def owner_cam(self, acc, cam):
        mine = [p for p in self.S['parcels'] if p['owner'] == acc['id']]
        return any(poly_dist(cam, q['poly']) * self.MPX <= cam.get('range_m', 9000) for q in mine)

    def area_ha(self, poly):
        a, j = 0, len(poly) - 1
        for i in range(len(poly)):
            a += (poly[j][0] + poly[i][0]) * (poly[j][1] - poly[i][1])
            j = i
        return jround(abs(a / 2) * self.MPX * self.MPX / 1000) / 10

    def zone_at(self, p):
        for z in self.site['zones']:
            if in_poly(p, z['poly']):
                return z['id']
        return None

    def zone_near(self, p):
        return self.zone_at(p) or min(self.site['zones'], key=lambda z: poly_dist(p, z['poly']))['id']

    def zone_name(self, zid, lang):
        z = by_id(self.site['zones'], zid)
        return z['name'][lang] if z else zid

    def initial(self):
        t, s = now(), self.site
        return {
            'v': 1, 'mode': 'sim' if self.sim else 'live', 'updated': t,
            'weather': {'fwi': 41, 'danger': 2, 'wind_kmh': 28, 'wind_to': 120},
            'base': s['base'],
            'zones': [{'id': z['id'], 'name': z['name'], 'poly': z['poly'], 'level': 1} for z in s['zones']],
            'hamlets': s['hamlets'], 'roads': s['roads'], 'central': s['central'], 'peaks': s['peaks'],
            'drone': {'x': s['central']['x'], 'y': s['central']['y'], 'status': 'home', 'target': None},
            'siren': False,
            'nodes': [self.make_node(n) for n in s['nodes']],
            'alerts': [], 'fires': [], 'hotspots': [],
            'firms': {'status': 'off', 'origin': None, 'updated': None, 'last_pass': None, 'error': None},
            'resident': [], 'messages': [], 'held': 0, 'next_update': None,
            'burns': [{'id': 'B1', 'node': 'N04', 'zone': 'Z6', 'parcel': 'P2', 'start': t - 3600_000, 'end': t + 3 * 3600_000, 'by': 'o1',
                       'ts': t - 26 * 3600_000, 'status': 'approved', 'decided_by': 'u2', 'decided_at': t - 20 * 3600_000, 'note': ''}],
            'reports': [],
            'parcels': [{'id': p['id'], 'name': p['name'], 'owner': p['owner'], 'use': p['use'], 'poly': p['poly'],
                         'ha': self.area_ha(p['poly']), 'zone': self.zone_near(poly_centre(p['poly']))} for p in s['parcels']],
            'tests': [], 'audit': [], 'users': [], 'accounts': [], 'telemetry': None, 'cameras': [],
        }

    def restore(self):
        """After a restart the node picks up where it was: alerts, fires, burns, messages."""
        try:
            d = json.load(open(self.state_path, encoding='utf-8'))
            self.S, self.seq = d['S'], d['seq']
            ids = [n['id'] for n in self.S['nodes']]
            if not ids or not set(ids) <= {n['id'] for n in self.site['nodes']}:
                return False                  # the sensor list in site.json changed: start from it
            # (a subset is fine: with the hardware linked, only the real sensors are kept)
            if not self.S.get('telemetry'):
                self.S['telemetry'] = self.telemetry_init(self.S['nodes'], now())
            for m in self.S['messages']:          # cut off while sending: send it again
                if m['status'] == 'sending':
                    m['status'] = 'queued'
            return True
        except (OSError, ValueError, KeyError):
            return False

    def save(self):
        tmp = self.state_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'S': self.S, 'seq': self.seq}, f, ensure_ascii=False)
        os.replace(tmp, self.state_path)

    def next(self):
        self.seq += 1
        return self.seq - 1

    def refresh_accounts(self):
        own = self.acc.parcel_owner
        for p in self.S['parcels']:
            p['owner'] = own.get(p['id'])
        self.S['users'] = [self.acc.public(a) for a in self.acc.list]
        self.S['accounts'] = [self.acc.admin(a) for a in self.acc.list]

    def audit(self, user, act, args=None):
        e = {'ts': now(), 'user': user, 'act': act, 'args': args or {}}
        self.S['audit'].insert(0, e)
        del self.S['audit'][500:]
        with open(self.audit_path, 'a', encoding='utf-8') as f:          # the audit file in flash: never trimmed
            f.write(json.dumps(e, ensure_ascii=False) + '\n')

    def set_zone(self, zid, lvl):
        z = by_id(self.S['zones'], zid)
        if z:
            z['level'] = lvl

    def nearest_node(self, p):
        return min(self.S['nodes'], key=lambda n: dist(n, p))

    def owners_near(self, p):
        out = []
        for q in self.S['parcels']:
            if q['owner'] and q['owner'] not in out and poly_dist(p, q['poly']) <= self.OWNER_NEAR:
                out.append(q['owner'])
        return out

    def km(self, px):
        return '%.1f' % (px * self.MPX / 1000)

    @staticmethod
    def fusion(node_score, fwi, corroborated):
        """S = 0.6 x node score + 25 x min(FWI/38, 1) + 15 if corroborated, capped at 100."""
        return min(100, jround(0.6 * node_score + 25 * min(fwi / 38, 1) + (15 if corroborated else 0), 1))

    # ---------- SMS (wording to co-design; the modem is simulated on the PC) ----------
    def queue(self, prio, to, count, lang, text, extra=None):
        info = sms_info(text)
        m = {'id': 'M%d' % self.next(), 'ts': now(), 'prio': prio, 'to': to, 'count': count, 'lang': lang, 'text': text,
             'status': 'queued', 'tries': 0, 'enc': info['enc'], 'len': info['len'], 'parts': info['parts']}
        m.update(extra or {})
        self.S['messages'].insert(0, m)
        return m

    def queue_owners(self, prio, ids, ar, fr, extra=None):
        """Each owner's own phone plus the people they chose, one message per language."""
        by, n = {'ar': [], 'fr': []}, {'ar': 0, 'fr': 0}
        for uid in ids:
            acc = self.acc.get(uid)
            if not acc:
                continue
            for c in [{'lang': acc.get('sms_lang')}] + (acc.get('contacts') or []):
                l = 'fr' if c.get('lang') == 'fr' else 'ar'
                n[l] += 1
                if uid not in by[l]:
                    by[l].append(uid)
        first = True
        for l in ('ar', 'fr'):
            if not n[l]:
                continue
            x = dict(extra or {}, owners=by[l])
            if not first:
                x.pop('failFirst', None)
            self.queue(prio, 'owner', n[l], l, gsm_safe(fr) if l == 'fr' else ar, x)
            first = False

    def tell_owner(self, acc, prio, ar, fr, ref):
        l = 'fr' if acc.get('sms_lang') == 'fr' else 'ar'
        self.queue(prio, 'owner', 1, l, gsm_safe(fr) if l == 'fr' else ar, {'owners': [acc['id']], 'ref': ref, 'direct': True})

    def resident_text(self, f, lang):
        h, road, to = by_id(self.S['hamlets'], f['hamlet']), by_id(self.S['roads'], f['evac']['road']), by_id(self.S['hamlets'], f['evac']['to'])
        frm = bearing(h, f)
        if to and to['name']['fr'] in road['name']['fr']:
            to = None
        if lang == 'ar':
            return ('PyroNet: حريق مؤكد على بعد ' + str(f['dist_km']) + ' كم ' + AR_AT[d8(frm)] + ' ' + h['name']['ar'] +
                    ' ويتجه نحوكم. غادروا الآن عبر ' + road['name']['ar'] + (' إلى ' + to['name']['ar'] if to else '') + '. اتبعوا الحماية المدنية.')
        de = " d'" if h['name']['fr'][0] in 'AEIOUÂÀÉÈÎÏ' else ' de '
        return gsm_safe('PyroNet: FEU CONFIRMÉ à ' + str(f['dist_km']) + ' km ' + FR_AT[d8(frm)] + de + h['name']['fr'] +
                        ', il vient vers vous. Partez vite par la ' + road['name']['fr'] + (' vers ' + to['name']['fr'] if to else '') +
                        '. Suivez la Protection civile')

    def civil_text(self):
        fires = sorted(self.live_fires(), key=lambda f: f['rank'])
        parts = ['P%d %s (%s, %d maisons%s)' % (f['rank'], f['id'], FUEL_FR.get(f['fuel'], f['fuel']), f['homes'],
                                                 ', %d min' % f['arrival'] if f['arrival'] is not None else '') for f in fires]
        return 'PyroNet: %d %s' % (len(fires), 'feux. ' if len(fires) > 1 else 'feu. ') + '. '.join(parts) + '. Itinéraires sur Watchtower.'

    # ---------- fires ----------
    def live_fires(self):
        return [f for f in self.S['fires'] if f['status'] == 'active']

    def burning(self):
        return [f for f in self.live_fires() if f.get('phase') != 'contained']

    def free_fire_id(self):
        return next((c for c in 'ABCDEFGHJKLMNPQRSTUVWXYZ' if not by_id(self.S['fires'], c)), 'F%d' % self.next())

    def relevel(self):
        """Sectors and sensors back to what the remaining alerts and fires say."""
        S, base = self.S, 1 if self.S['weather']['danger'] >= 1 else 0
        for z in S['zones']:
            z['level'] = base
        for n in S['nodes']:
            n['level'] = 1
        for a in S['alerts']:
            if a['status'] == 'pending':
                self.set_zone(a['zone'], max(2, (by_id(S['zones'], a['zone']) or {}).get('level', 0)))
                n = by_id(S['nodes'], a['node'])
                if n:
                    n['level'] = max(n['level'], 2)
        for f in self.live_fires():
            self.set_zone(f['zone'], 3)
            n = by_id(S['nodes'], f['node'])
            if n:
                n['level'] = 3

    def fire_calm(self):
        self.S['siren'] = bool(self.burning())
        if not self.burning():
            self.S['next_update'] = None

    def team_sms(self, prio, fr, ar, f):
        ref = {'ref': f['zone'] + ' · ' + f['node']}
        self.queue(prio, 'civil', 3, 'fr', fr, ref)
        self.queue(prio, 'rangers', 4, 'fr', fr, ref)
        self.queue(prio, 'rangers', 2, 'ar', ar, ref)

    @staticmethod
    def spread(f):
        """Spread forecast as the ML engine is expected to return it: ellipses in map units."""
        th = math.radians(f['heading'])
        ux, uy, g = math.sin(th), -math.cos(th), f.get('growth') or 1

        def e(mn, ln, wd, unc):
            return {'min': mn, 'cx': f['x'] + ux * ln * 0.45, 'cy': f['y'] + uy * ln * 0.45, 'rx': ln / 2 + 8, 'ry': wd / 2,
                    'rot': f['heading'] - 90, 'unc': unc}
        return [e(30, f['rate'] * 30 * g, f['rate'] * 12 * g, 0.2), e(60, f['rate'] * 60 * g, f['rate'] * 22 * g, 0.35)]

    def fire_def(self, al):
        """Stand-in for the ML engine: the worked-example fire at this sensor, or a plain fire at the place."""
        if al.get('source') != 'report':
            for k, d in self.fire_defs.items():
                if d['node'] == al['node'] and not by_id(self.S['fires'], k):
                    return k, d
        fid = next((c for c in 'DEFGHJKLMN' if not by_id(self.S['fires'], c)), 'F%d' % self.next())
        n = by_id(self.S['nodes'], al['node'])
        p = al if al.get('x') is not None else n
        return fid, {'x': p['x'], 'y': p['y'], 'zone': al['zone'], 'node': al['node'], 'fuel': 'scrub', 'homes': 0, 'people': 0,
                     'arrival': None, 'hamlet': None, 'heading': self.S['weather']['wind_to'], 'rate': 2.2, 'intensity': 1,
                     'dist_km': None, 'means': {'tankers': 1, 'crews': 1}, 'route': [], 'evac': None,
                     'reasons': [['rs_reported']] if al.get('source') == 'report' else []}

    def make_fire(self, fid, d, alert_id=None):
        f = by_id(self.S['fires'], fid)
        if f and f['status'] == 'active':
            return f
        f = dict(json.loads(json.dumps(d)), id=fid, alert=alert_id, status='active', ts=now(), growth=1, overridden=None)
        f['spread'] = self.spread(f)
        self.S['fires'].append(f)
        self.set_zone(f['zone'], 3)
        n = by_id(self.S['nodes'], f['node'])
        if n:
            n['level'] = 3
        self.rank()
        self.S['siren'] = True
        if not self.S['next_update']:
            self.S['next_update'] = now() + UPDATE_EVERY_S * 1000
        if f['hamlet']:
            h = by_id(self.S['hamlets'], f['hamlet'])
            fr, ar = self.resident_text(f, 'fr'), self.resident_text(f, 'ar')
            self.S['resident'].append({'fire': fid, 'hamlet': f['hamlet'], 'phones': h['phones'], 'approvals': [], 'status': 'draft',
                                       'text': {'fr': fr, 'ar': ar}, 'info': {'fr': sms_info(fr), 'ar': sms_info(ar)}})
        return f

    def rank(self):
        """Stands in for the ML engine: people first, then time to reach them. An operator's order is kept."""
        fires = self.live_fires()
        for f in self.S['fires']:
            if f['status'] != 'active':
                f['rank'] = None
        if any(f.get('overridden') for f in fires):     # the operator's order, new fires last, no gap
            for i, f in enumerate(sorted(fires, key=lambda f: f.get('rank') or 999)):
                f['rank'] = i + 1
            return

        def cmp(a, b):
            if b['people'] != a['people'] and (a['people'] == 0 or b['people'] == 0):
                return b['people'] - a['people']
            ta = 999 if a['arrival'] is None else a['arrival']
            tb = 999 if b['arrival'] is None else b['arrival']
            return ta - tb
        for i, f in enumerate(sorted(fires, key=functools.cmp_to_key(cmp))):
            f['rank'] = i + 1

    def notify_confirmed(self, f):
        ref = {'ref': f['zone'] + ' · ' + f['node']}
        self.queue(3, 'civil', 3, 'fr', self.civil_text())
        self.queue(3, 'rangers', 4, 'fr', 'PyroNet: NIVEAU 3 FEU CONFIRMÉ, zone ' + self.zone_name(f['zone'], 'fr') + ', capteur ' + f['node'] +
                   '. Photo et itinéraire sur Watchtower.', ref)
        self.queue(3, 'rangers', 2, 'ar', 'PyroNet: المستوى 3 حريق مؤكد، منطقة ' + self.zone_name(f['zone'], 'ar') + '، المستشعر ' + f['node'] +
                   '. الصورة والمسار على برج المراقبة.', ref)
        self.owners_fire(f, True)

    def owners_fire(self, f, fail_first=False):
        self.queue_owners(3, self.owners_near(f), 'PyroNet: تأكد حريق قرب قطعتكم في ' + self.zone_name(f['zone'], 'ar') + '. ابتعدوا عنه واتبعوا تعليمات الحماية المدنية.',
                          'PyroNet: FEU CONFIRMÉ près de votre parcelle, zone ' + self.zone_name(f['zone'], 'fr') + '. Éloignez-vous du feu et suivez la Protection civile.',
                          {'failFirst': bool(fail_first), 'ref': f['zone'] + ' · ' + f['node']})

    def drone_to(self, al):
        n = by_id(self.S['nodes'], al['node'])
        self.S['drone'].update(status='flying', target={'x': n['x'] + 12, 'y': n['y'] - 10, 'alert': al['id'], 'node': n['id']})

    def drone_home(self):
        c = self.S['central']
        self.S['drone'].update(status='returning', target={'x': c['x'], 'y': c['y']})

    # ---------- sessions and rights ----------
    def allowed(self, tk, typ):
        """The user id when this session's account may do this action, else None."""
        acc, _ = self.acc.session(tk)
        r = RULES.get(typ)
        if not acc or not r:
            return None
        if acc.get('must_change') and r != 'self':
            return None
        role = acc['role']
        if r == 'field' and (role == 'tech' or role in CAN_ACT):
            return acc['id']
        if r == 'self' or (r == 'act' and role in CAN_ACT) or (r == 'test' and role == 'tech') or \
                (r == 'own' and role == 'owner') or (r == 'admin' and role == 'admin'):
            return acc['id']
        return None

    def act(self, a, tk):
        """Run one action from a screen. False when refused, else the answer ({ok, ...})."""
        typ = a.get('type')
        user = self.allowed(tk, typ)
        fn = getattr(self, 'do_' + typ, None) if typ in RULES else None
        if not user or not fn:
            return False
        r = fn(a, user)
        self.dirty = True
        return r or {'ok': True}

    # ---------- response team ----------
    def do_confirm(self, a, user):
        al = by_id(self.S['alerts'], a.get('alert'))
        if not al or al['status'] != 'pending':
            return
        al.update(status='confirmed', by=user, done=now())
        self.audit(user, 'a_auto' if a.get('auto') else 'a_confirm', {'x': al['id']})
        old = by_id(self.S['fires'], al.get('fire')) if al.get('fire') else None
        if old and old['status'] == 'active':
            f = old
        else:
            fid, d = (al['fire'], self.fire_defs[al['fire']]) if al.get('fire') in self.fire_defs else self.fire_def(al)
            if old:          # an earlier fire at this sensor went out: a new fire, with a new letter
                fid = self.free_fire_id()
            f = self.make_fire(fid, d, al['id'])
        self.notify_confirmed(f)
        self.drone_home()

    def do_reject(self, a, user):
        al = by_id(self.S['alerts'], a.get('alert'))
        if not al or al['status'] != 'pending':
            return
        al.update(status='rejected', by=user, reason=a.get('reason'), done=now())
        self.audit(user, 'a_reject', {'x': al['id'], 'r': a.get('reason')})
        self.set_zone(al['zone'], 1 if self.S['weather']['danger'] >= 1 else 0)
        n = by_id(self.S['nodes'], al['node'])
        if n:
            n['level'] = 1
        self.drone_home()

    def do_rank(self, a, user):
        lst = sorted(self.live_fires(), key=lambda f: f['rank'])
        i = next((k for k, f in enumerate(lst) if f['id'] == a.get('fire')), -1)
        j = i - 1 if a.get('dir') == 'up' else i + 1
        if i < 0 or j < 0 or j >= len(lst):
            return
        lst[i]['rank'], lst[j]['rank'] = lst[j]['rank'], lst[i]['rank']
        lst[i]['overridden'] = lst[j]['overridden'] = user
        self.audit(user, 'a_rank', {'x': lst[i]['id'], 'r': lst[i]['rank']})

    def do_approve(self, a, user):
        """A resident-wide SMS needs two different people."""
        r = next((x for x in self.S['resident'] if x['fire'] == a.get('fire')), None)
        if not r or r['status'] != 'draft' or user in r['approvals']:
            return
        r['approvals'].append(user)
        self.audit(user, 'a_approve', {'x': a['fire']})
        if len(r['approvals']) >= 2:
            r.update(status='sent', sent=now())
            self.audit('system', 'a_sent', {'x': a['fire']})
            ar = jround(r['phones'] * 0.55)
            f = by_id(self.S['fires'], a['fire'])
            rr = f['zone'] + ' · ' + f['node'] if f else ''
            self.queue(3, 'residents', ar, 'ar', r['text']['ar'], {'hamlet': r['hamlet'], 'ref': rr})
            self.queue(3, 'residents', r['phones'] - ar, 'fr', r['text']['fr'], {'hamlet': r['hamlet'], 'ref': rr})

    # the team on the ground: contained (watched, no forecast, no siren), flared up again, or out
    def do_fire_contain(self, a, user):
        f = by_id(self.S['fires'], a.get('fire'))
        if not f or f['status'] != 'active':
            return {'ok': False, 'error': 'closed'}
        if f.get('phase') == 'contained':
            return {'ok': False, 'error': 'already'}
        f.update(phase='contained', contained_at=now(), contained_by=user, spread=[])
        self.audit(user, 'a_contain', {'x': f['id']})
        self.fire_calm()
        self.team_sms(2, 'PyroNet: feu %s MAITRISE, zone %s. Surveillance maintenue sur place.' % (f['id'], self.zone_name(f['zone'], 'fr')),
                      'PyroNet: تمت السيطرة على الحريق %s، منطقة %s. تستمر المراقبة في المكان.' % (f['id'], self.zone_name(f['zone'], 'ar')), f)
        return {'ok': True}

    def do_fire_reopen(self, a, user):
        f = by_id(self.S['fires'], a.get('fire'))
        if not f or f['status'] != 'active' or f.get('phase') != 'contained':
            return {'ok': False, 'error': 'closed'}
        f.pop('phase', None)
        f.update(reopened_at=now(), reopened_by=user)
        f['spread'] = self.spread(f)
        self.audit(user, 'a_reopen', {'x': f['id']})
        self.fire_calm()
        if not self.S['next_update']:
            self.S['next_update'] = now() + UPDATE_EVERY_S * 1000
        self.team_sms(3, 'PyroNet: NIVEAU 3 REPRISE du feu %s, zone %s. Voir Watchtower.' % (f['id'], self.zone_name(f['zone'], 'fr')),
                      'PyroNet: المستوى 3 عودة اشتعال الحريق %s، منطقة %s. انظروا برج المراقبة.' % (f['id'], self.zone_name(f['zone'], 'ar')), f)
        return {'ok': True}

    def do_fire_out(self, a, user):
        f = by_id(self.S['fires'], a.get('fire'))
        if not f or f['status'] != 'active':
            return {'ok': False, 'error': 'closed'}
        f.update(status='out', out_at=now(), out_by=user, spread=[])
        for r in self.S['resident']:        # a resident alert nobody sent is no longer needed
            if r['fire'] == f['id'] and r['status'] == 'draft':
                r['status'] = 'cancelled'
        self.audit(user, 'a_out', {'x': f['id']})
        self.rank()
        self.relevel()
        self.fire_calm()
        if not self.live_fires() and self.S['drone']['status'] != 'home':
            self.drone_home()
        self.team_sms(2, 'PyroNet: feu %s ETEINT, zone %s.' % (f['id'], self.zone_name(f['zone'], 'fr')),
                      'PyroNet: أُطفئ الحريق %s، منطقة %s.' % (f['id'], self.zone_name(f['zone'], 'ar')), f)
        self.queue_owners(2, self.owners_near(f), 'PyroNet: أُطفئ الحريق قرب قطعتكم في ' + self.zone_name(f['zone'], 'ar') + '. شكرًا لحذركم.',
                          'PyroNet: le feu près de votre parcelle, zone ' + self.zone_name(f['zone'], 'fr') + ', est éteint. Merci de votre vigilance.',
                          {'ref': f['zone'] + ' · ' + f['node']})
        return {'ok': True}

    def do_burn_decide(self, a, user):
        b = by_id(self.S['burns'], a.get('burn'))
        if not b:
            return {'ok': False, 'error': 'unknown'}
        if b['status'] != 'declared':
            return {'ok': False, 'error': 'closed'}
        ok = bool(a.get('ok'))
        code = a.get('reason') if a.get('reason') in BURN_NO else None
        reason = None if code else clean(a.get('reason'), 140)
        if not ok and not code and not reason:
            return {'ok': False, 'error': 'reason_empty'}
        b.update(status='approved' if ok else 'refused', decided_by=user, decided_at=now())
        if not ok:
            b['reason_code' if code else 'reason'] = code or reason
        self.audit(user, 'a_burn_ok' if ok else 'a_burn_no', {'x': b['id']})
        acc, q = self.acc.get(b['by']), by_id(self.S['parcels'], b['parcel'])
        if acc and q:
            when = dm(b['start']) + ' ' + hhmm(b['start']) + '-' + hhmm(b['end'])
            if ok:
                self.tell_owner(acc, 1, 'PyroNet: تمت الموافقة على الحرق في ' + q['name']['ar'] + ' يوم ' + when + '. احتفظوا بالماء قربكم ولا تحرقوا عند هبوب ريح قوية.',
                                'PyroNet: brûlage ' + q['name']['fr'] + ' le ' + when + " ACCEPTÉ. Gardez de l'eau à portée et ne brûlez pas par vent fort.", b['id'])
            else:
                self.tell_owner(acc, 1, 'PyroNet: رُفض طلب الحرق في ' + q['name']['ar'] + ' يوم ' + when + '. السبب: ' + (BURN_NO[code]['ar'] if code else reason),
                                'PyroNet: brûlage ' + q['name']['fr'] + ' le ' + when + ' REFUSÉ. Motif: ' + (BURN_NO[code]['fr'] if code else reason), b['id'])

    # ---------- technician ----------
    def do_field_cmd(self, a, user):
        """A command to the ESP32 hardware (camera wake, recalibration, weather, test SMS, buzzer, numbers)."""
        if not self.link:
            return {'ok': False, 'error': 'no_link'}
        acc = self.acc.by_id(user) if hasattr(self.acc, 'by_id') else next((x for x in self.acc.list if x['id'] == user), None)
        if not acc or not self.link.allowed(a.get('cmd'), acc['role'], acc['role'] in CAN_ACT):
            return {'ok': False, 'error': 'denied'}
        r = self.link.command(a.get('cmd'), a.get('arg'), user)
        if r.get('ok'):
            self.audit(user, 'a_field', {'x': a.get('cmd')})
        return r

    def do_chain_test(self, a, user):
        n = by_id(self.S['nodes'], a.get('node'))
        if not n:
            return {'ok': False, 'error': 'unknown'}
        if any(x['status'] == 'running' for x in self.S['tests']):
            return {'ok': False, 'error': 'busy'}
        t = {'id': 'T%d' % (100 + self.next()), 'node': n['id'], 'by': user, 'ts': now(), 'status': 'running', 'cur': 0, 'step_at': now(),
             'steps': [{'k': k, 'status': 'wait'} for k in TEST_STEPS]}
        t['steps'][0]['status'] = 'run'
        self.S['tests'].insert(0, t)
        del self.S['tests'][8:]
        self.audit(user, 'a_test', {'x': n['id']})
        return {'ok': True, 'id': t['id']}

    def field_rec(self, wid):
        F = self.S.get('field') or {}
        return next((r for r in F.get('nodes', []) if r.get('wid') == wid), None)

    def answers(self, n, t):
        """Does the sensor answer a radio ping? Simulated on the PC: yes unless it has gone silent."""
        return not n.get('silent') and t - n['last'] < SILENT_AFTER_S * 1000

    def run_tests(self, t):
        for x in self.S['tests']:
            if x['status'] != 'running' or t < x['step_at']:
                continue
            st, n, el = x['steps'][x['cur']], by_id(self.S['nodes'], x['node']), t - x['step_at']

            def done(ok, info=None, wait=0):
                st.update(status='ok' if ok else 'fail', ms=el, info=info)
                if not ok:
                    for s in x['steps']:
                        if s['status'] == 'wait':
                            s['status'] = 'skip'
                    x.update(status='failed', end=t, fail=st['k'])
                    if n:
                        n['test'] = {'ts': t, 'ok': False, 'id': x['id'], 'step': st['k']}
                    self.audit('system', 'a_test_fail', {'x': x['node'], 's': st['k']})
                    return
                x['cur'] += 1
                if x['cur'] >= len(x['steps']):
                    x.update(status='ok', end=t)
                    if n:
                        n['test'] = {'ts': t, 'ok': True, 'id': x['id']}
                    self.audit('system', 'a_test_ok', {'x': x['node']})
                    return
                x['steps'][x['cur']]['status'] = 'run'
                x['step_at'] = t + wait
            k = st['k']
            if k == 'radio':
                if el < 1800:
                    continue
                if not self.answers(n, t):            # three tries, then the test stops here
                    if el >= 6000:
                        done(False, {'tries': 3})
                    continue
                n['last'] = t
                done(True, {'rssi': n['rssi'], 'hops': 1 if n['zone'] in ('Z1', 'Z2') else 2, 'rt': 640 + (ord(n['id'][2]) * 37) % 500})
            elif k == 'sensor':
                if el < 2200:
                    continue
                rec = self.field_rec(n['id'])
                if rec:            # a real PyroNet node: its last frame says what works
                    f = rec.get('f') or {}
                    fresh = t - rec.get('ts', 0) < 120000
                    th = 'BME280' if f.get('p') else ('DHT11' if f.get('t') is not None else '-')
                    done(fresh and th != '-', {'field': 1, 'th': th, 'cal': bool(f.get('calibrating')),
                                               'cam': 'awake' if f.get('camAwake') else 'asleep', 'via': f.get('via')})
                else:
                    done(True, {'bat': n['battery'], 'smoke': 'ok', 'cam': 'ok', 'ir': 'ok'})
            elif k == 'central':
                if el >= 900:
                    done(True, {'rules': 'ok'})
            elif k == 'sms':
                if not x.get('sms'):
                    x['sms'] = self.queue(1, 'test', 1, 'fr', 'PyroNet TEST %s: chaine %s OK (radio, capteurs, noeud central, SMS). Aucune action.' % (x['id'], x['node']),
                                          {'test': x['id']})['id']
                    continue
                m = by_id(self.S['messages'], x['sms'])
                if m and m['status'] == 'delivered':
                    done(True, {'s': jround((m['deliver_at'] - x['step_at']) / 100) / 10})
                elif el > 45000:
                    done(False, {'status': m['status'] if m else 'lost'})
            elif k == 'screen':
                if el >= 600:
                    done(True, {'rt': el})

    # ---------- administrator ----------
    def set_parcels(self, uid, ids):
        for p in self.S['parcels']:
            want = p['id'] in ids
            if want and (not p['owner'] or p['owner'] == uid):
                p['owner'] = uid
            elif not want and p['owner'] == uid:
                p['owner'] = None
            self.acc.parcel_owner[p['id']] = p['owner']

    def do_user_create(self, a, admin):
        import re
        u = a.get('user') or {}
        username, name = str(u.get('username') or '').strip().lower(), clean(u.get('name'), 60)
        if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{2,31}', username):
            return {'ok': False, 'error': 'username_bad'}
        if self.acc.by_username(username):
            return {'ok': False, 'error': 'username_taken'}
        if not name:
            return {'ok': False, 'error': 'name_empty'}
        if u.get('role') not in ROLES:
            return {'ok': False, 'error': 'role_bad'}
        uid = {'owner': 'o', 'tech': 't', 'admin': 'a'}.get(u['role'], 'u') + str(100 + self.next())
        pw = temp_password()
        self.acc.list.append({'id': uid, 'username': username, 'pw': hash_password(pw), 'name': name, 'role': u['role'],
                              'must_change': True, 'created': now()})
        if u['role'] == 'owner':
            self.set_parcels(uid, u.get('parcels') or [])
        self.acc.save()
        self.refresh_accounts()
        self.audit(admin, 'a_user_new', {'x': name})
        return {'ok': True, 'id': uid, 'username': username, 'name': name, 'password': pw}

    def do_user_update(self, a, admin):
        acc = self.acc.get(a.get('user'))
        if not acc:
            return {'ok': False, 'error': 'unknown'}
        if acc['id'] == admin and (a.get('disabled') or (a.get('role') is not None and a.get('role') != 'admin')):
            return {'ok': False, 'error': 'self'}         # nobody can lock themselves out
        if a.get('name') is not None:
            n = clean(a['name'], 60)
            if not n:
                return {'ok': False, 'error': 'name_empty'}
            acc['name'] = n
        if a.get('role') is not None:
            if a['role'] not in ROLES:
                return {'ok': False, 'error': 'role_bad'}
            acc['role'] = a['role']
        if acc['role'] == 'owner' and a.get('parcels') is not None:
            self.set_parcels(acc['id'], a['parcels'])
        if acc['role'] != 'owner':
            self.set_parcels(acc['id'], [])
        if a.get('disabled') is not None and bool(a['disabled']) != bool(acc.get('disabled')):
            acc['disabled'] = bool(a['disabled'])
            if acc['disabled']:
                self.acc.drop_sessions(acc['id'])
            self.audit(admin, 'a_user_off' if acc['disabled'] else 'a_user_on', {'x': acc['name']})
        else:
            self.audit(admin, 'a_user_edit', {'x': acc['name']})
        self.acc.save()
        self.refresh_accounts()
        return {'ok': True}

    def do_user_reset(self, a, admin):
        acc = self.acc.get(a.get('user'))
        if not acc:
            return {'ok': False, 'error': 'unknown'}
        pw = temp_password()
        acc['pw'], acc['must_change'] = hash_password(pw), True
        self.acc.tries.pop(acc['username'], None)
        self.acc.drop_sessions(acc['id'])        # signed out everywhere
        self.acc.save()
        self.refresh_accounts()
        self.audit(admin, 'a_user_reset', {'x': acc['name']})
        return {'ok': True, 'id': acc['id'], 'username': acc['username'], 'name': acc['name'], 'password': pw}

    def do_password_change(self, a, user):
        acc, pw = self.acc.get(user), str(a.get('new') or '')
        if not acc.get('must_change') and not check_password(acc['pw'], str(a.get('old') or '')):
            return {'ok': False, 'error': 'old_bad'}
        if len(pw) < MIN_PASS:
            return {'ok': False, 'error': 'too_short'}
        low, first = pw.lower(), acc['username'].replace('.', ' ').replace('_', ' ').replace('-', ' ').split()[0]
        if acc['username'] in low or (len(first) >= 4 and first in low):
            return {'ok': False, 'error': 'is_username'}
        if check_password(acc['pw'], pw):
            return {'ok': False, 'error': 'same'}
        acc['pw'] = hash_password(pw)
        acc.pop('must_change', None)
        self.acc.save()
        self.refresh_accounts()
        self.audit(user, 'a_pass')
        return {'ok': True}

    # ---------- landowners ----------
    def do_contact_self(self, a, user):
        acc, p = self.acc.get(user), phone(a.get('phone'))
        if not p:
            return {'ok': False, 'error': 'phone_bad'}
        if a.get('sms_lang') not in ('ar', 'fr'):
            return {'ok': False, 'error': 'lang_bad'}
        acc['phone'], acc['sms_lang'] = p, a['sms_lang']
        self.acc.save()
        self.audit(user, 'a_contacts')
        return {'ok': True}

    def do_contact_add(self, a, user):
        acc = self.acc.get(user)
        lst = acc.setdefault('contacts', [])
        p, name = phone(a.get('phone')), clean(a.get('name'), 60)
        if len(lst) >= MAX_CONTACTS:
            return {'ok': False, 'error': 'too_many'}
        if not name:
            return {'ok': False, 'error': 'name_empty'}
        if not p:
            return {'ok': False, 'error': 'phone_bad'}
        if p == acc.get('phone') or any(c['phone'] == p for c in lst):
            return {'ok': False, 'error': 'phone_dup'}
        lst.append({'id': 'c%d' % (100 + self.next()), 'name': name, 'phone': p, 'lang': 'fr' if a.get('lang') == 'fr' else 'ar'})
        self.acc.save()
        self.audit(user, 'a_contacts')
        return {'ok': True}

    def do_contact_remove(self, a, user):
        acc = self.acc.get(user)
        before = acc.get('contacts') or []
        acc['contacts'] = [c for c in before if c['id'] != a.get('contact')]
        if len(acc['contacts']) == len(before):
            return {'ok': False, 'error': 'unknown'}
        self.acc.save()
        self.audit(user, 'a_contacts')
        return {'ok': True}

    def do_burn_declare(self, a, user):
        """A planned burn is a request: it only explains smoke once someone on duty has accepted it."""
        q, t = by_id(self.S['parcels'], a.get('parcel')), now()
        try:
            start, end = int(a.get('start') or 0), int(a.get('end') or 0)
        except (TypeError, ValueError):
            start = end = 0
        if not q or q['owner'] != user:
            return {'ok': False, 'error': 'parcel_bad'}
        if not start or not end:
            return {'ok': False, 'error': 'time_bad'}
        if start < t - 10 * 60_000:
            return {'ok': False, 'error': 'past'}
        if start > t + BURN_AHEAD_D * 24 * 3600_000:
            return {'ok': False, 'error': 'too_far'}
        if end <= start:
            return {'ok': False, 'error': 'end_before'}
        if end - start > BURN_MAX_H * 3600_000:
            return {'ok': False, 'error': 'too_long'}
        if any(b['by'] == user and b['status'] in ('declared', 'approved') and b['start'] < end and b['end'] > start for b in self.S['burns']):
            return {'ok': False, 'error': 'overlap'}
        b = {'id': 'B%d' % (100 + self.next()), 'parcel': q['id'], 'zone': q['zone'], 'node': self.nearest_node(poly_centre(q['poly']))['id'],
             'by': user, 'ts': t, 'start': start, 'end': end, 'note': clean(a.get('note'), 140), 'status': 'declared'}
        self.S['burns'].insert(0, b)
        self.audit(user, 'a_burn_req', {'x': b['id'], 'p': q['id']})
        return {'ok': True, 'id': b['id']}

    def do_burn_cancel(self, a, user):
        b = by_id(self.S['burns'], a.get('burn'))
        if not b or b['by'] != user:
            return {'ok': False, 'error': 'unknown'}
        if b['status'] not in ('declared', 'approved') or b['end'] < now():
            return {'ok': False, 'error': 'closed'}
        b.update(status='cancelled', decided_at=now())
        self.audit(user, 'a_burn_cancel', {'x': b['id']})
        return {'ok': True}

    def do_report(self, a, user):
        """Smoke or fire seen by a landowner: a pending alert, never escalated by itself.
        Next to an alert already being checked (1.5 km) it adds a cue instead."""
        t = now()
        last = next((r for r in self.S['reports'] if r['by'] == user), None)
        if last and t - last['ts'] < REPORT_EVERY_S * 1000:
            return {'ok': False, 'error': 'too_soon', 's': -(-(last['ts'] + REPORT_EVERY_S * 1000 - t) // 1000)}
        kind, q = 'fire' if a.get('kind') == 'fire' else 'smoke', None
        if a.get('parcel'):
            q = by_id(self.S['parcels'], a['parcel'])
            if not q or q['owner'] != user:
                return {'ok': False, 'error': 'parcel_bad'}
            p = poly_centre(q['poly'])
        else:
            try:
                p = {'x': float(a.get('x')), 'y': float(a.get('y'))}
            except (TypeError, ValueError):
                return {'ok': False, 'error': 'outside'}
            if not (0 <= p['x'] <= self.W and 0 <= p['y'] <= self.H):
                return {'ok': False, 'error': 'outside'}
        acc, n, zone, note = self.acc.get(user), self.nearest_node(p), self.zone_near(p), clean(a.get('note'), 140)
        r = {'id': 'R%d' % (100 + self.next()), 'by': user, 'ts': t, 'kind': kind, 'parcel': q['id'] if q else None,
             'x': jround(p['x']), 'y': jround(p['y']), 'note': note}
        cue = ['cue_report_' + kind + ('_p' if q else '_gps'), {'u': acc['name'], 'w': q['name'] if q else ''}]
        who = {'id': user, 'name': acc['name'], 'phone': acc.get('phone')}
        al = next((x for x in self.S['alerts'] if x['status'] == 'pending' and
                   dist(x if x.get('x') is not None else by_id(self.S['nodes'], x['node']), p) <= self.SAT_NEAR), None)
        if al:
            al['cues'].append(cue)
            if note:
                al['cues'].append(['cue_note', {'t': note}])
            al['reports'] = (al.get('reports') or []) + [r['id']]
            al.setdefault('reporter', who)
            if not al['corroborated']:
                al['corroborated'], al['score'] = True, self.fusion(al['node_score'], al['fwi'], True)
                if not al.get('escalate_at') and not al.get('source') and al['score'] >= HIGH_CONFIDENCE:
                    al['escalate_at'] = t + ESCALATE_AFTER_S * 1000
        else:
            al = {'id': 'E%d' % (100 + self.next()), 'node': n['id'], 'zone': zone, 'ts': t, 'level': 2, 'source': 'report', 'kind': kind,
                  'reporter': who, 'report': r['id'], 'parcel': r['parcel'], 'reports': [r['id']], 'x': r['x'], 'y': r['y'],
                  'cues': [cue] + ([['cue_note', {'t': note}]] if note else []) + [['cue_report_near', {'d': self.km(dist(n, p)), 'n': n['id']}]],
                  'node_score': 60 if kind == 'fire' else 45, 'fwi': self.S['weather']['fwi'], 'corroborated': False, 'status': 'pending',
                  'thumbs': {'cam': '', 'ir': ''}, 'escalate_at': None}
            al['score'] = self.fusion(al['node_score'], al['fwi'], False)
            self.S['alerts'].insert(0, al)
            n['level'] = max(n['level'], 2)
            self.set_zone(zone, max(2, (by_id(self.S['zones'], zone) or {}).get('level', 0)))
            self.queue(2, 'rangers', 4, 'fr', 'PyroNet: NIVEAU 2 ' + ('FEU' if kind == 'fire' else 'FUMÉE') + ' SIGNALÉ(E) par un propriétaire, zone ' +
                       self.zone_name(zone, 'fr') + ', près de ' + n['id'] + '. À vérifier sur Watchtower.', {'ref': zone + ' · ' + n['id']})
        burn = next((b for b in self.S['burns'] if b['status'] == 'approved' and b['start'] <= t <= b['end'] and b['node'] == n['id']), None)
        if burn and all(c[0] != 'cue_burn_here' for c in al['cues']):
            al['cues'].append(['cue_burn_here', {'p': by_id(self.S['parcels'], burn['parcel'])['name'], 'a': hhmm(burn['start']), 'b': hhmm(burn['end'])}])
        r['alert'] = al['id']
        self.S['reports'].insert(0, r)
        self.audit(user, 'a_report', {'x': al['id']})
        return {'ok': True, 'id': r['id'], 'alert': al['id']}

    # ---------- radio: what the sensors send ----------
    def packet(self, p):
        """One decoded LoRa packet. Heartbeat: {"t":"hb","node":"N03","battery":81,"rssi":-84}.
        Event: {"t":"event","node":"N03","score":82,"plume":82,"heat":70,"pm":true,"neighbour":"N02"}.
        Any packet may carry readings: pm (PM2.5 µg/m³), co (ppm), temp (°C), rh (%), ir (flame 0-100), therm (°C).
        PyroNet field nodes (pyronet_link.py) add "voc", "co", "flame", "hot" (true) and "cnn" (fire CNN %, 0-100)."""
        n = by_id(self.S['nodes'], p.get('node'))
        if not n:
            return False
        t = now()
        n['last'] = t
        n.pop('silent', None)
        for k in ('battery', 'rssi', 'fw'):
            if k in p:
                n[k] = p[k]
        got = {READ_KEYS[k]: p[k] for k in p if k in READ_KEYS and isinstance(p[k], (int, float)) and not isinstance(p[k], bool)}
        if got:
            n['read'] = dict(n.get('read') or {}, **got)
            n['read_ts'] = now()
        if p.get('t') == 'event':
            self.suspect(n, p)
        self.dirty = True
        return True

    def suspect(self, n, p):
        """A sensor smells smoke: the rules turn it into a pending alert, a planned burn, or nothing."""
        if any(x['node'] == n['id'] and x['status'] == 'pending' for x in self.S['alerts']):
            return
        t, cues = now(), []
        if p.get('plume'):
            cues.append(['cue_plume', {'p': p['plume']}])
        if p.get('pm'):
            cues.append(['cue_pm'])
        # PyroNet field node cues (from the ESP32 central node over MQTT, see pyronet_link.py)
        for key in ('voc', 'co', 'flame', 'hot'):
            if p.get(key) is True:
                cues.append(['cue_' + key])
        if p.get('cnn'):
            cues.append(['cue_cnn', {'p': p['cnn']}])
        if p.get('neighbour'):
            cues.append(['cue_neighbour', {'n': p['neighbour']}])
        if self.S['weather']['danger'] >= 2:
            cues.append(['cue_danger'])
        corr = len([c for c in cues if c[0] != 'cue_danger']) >= 2
        score = self.fusion(p.get('score', 0), self.S['weather']['fwi'], corr)
        fire = next((k for k, d in self.fire_defs.items() if d['node'] == n['id']), None)
        al = {'id': 'E%d' % (100 + self.next()), 'node': n['id'], 'zone': n['zone'], 'ts': t, 'level': 2, 'cues': cues,
              'node_score': p.get('score', 0), 'fwi': self.S['weather']['fwi'], 'corroborated': corr, 'score': score,
              'plume': p.get('plume'), 'fire': fire, 'status': 'pending',
              'thumbs': p.get('thumbs') or {'cam': 'sim:cam:%d' % (p.get('plume') or 0), 'ir': 'sim:ir:%d' % (p.get('heat') or 0)},
              'escalate_at': t + ESCALATE_AFTER_S * 1000 if score >= HIGH_CONFIDENCE else None}
        self.S['alerts'].insert(0, al)
        n['level'] = 2
        burn = next((b for b in self.S['burns'] if b['status'] == 'approved' and b['node'] == n['id'] and b['start'] <= t <= b['end']), None)
        if burn:
            al.update(status='planned_burn', escalate_at=None, burn=burn['id'])
            n['level'] = 1
            self.audit('system', 'a_burn', {'x': al['id']})
            return
        self.set_zone(n['zone'], max(2, (by_id(self.S['zones'], n['zone']) or {}).get('level', 0)))
        self.queue(2, 'rangers', 4, 'fr', 'PyroNet: NIVEAU 2 FUMÉE SUSPECTÉE, zone ' + self.zone_name(n['zone'], 'fr') + ', capteur ' + n['id'] +
                   '. Vérification en cours sur Watchtower.', {'ref': n['zone'] + ' · ' + n['id']})
        self.queue_owners(2, self.owners_near(n), 'PyroNet: رُصد دخان قرب قطعتكم في ' + self.zone_name(n['zone'], 'ar') + '. التحقق جارٍ.',
                          'PyroNet: fumée détectée près de votre parcelle, zone ' + self.zone_name(n['zone'], 'fr') + '. Vérification en cours.',
                          {'ref': n['zone'] + ' · ' + n['id']})
        if score >= HIGH_CONFIDENCE:
            self.drone_to(al)

    # ---------- satellite detections (NASA FIRMS) ----------
    def from_latlon(self, lat, lon):
        P = self.site['map']['proj']
        n, s = 256 * 2 ** P['zoom'], math.sin(math.radians(lat))
        x, y = (lon + 180) / 360 * n, (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
        return {'x': (x - P['ox']) * P['scale'], 'y': (y - P['oy']) * P['scale']}

    def to_latlon(self, x, y):
        P = self.site['map']['proj']
        n = 256 * 2 ** P['zoom']
        wx, wy = x / P['scale'] + P['ox'], y / P['scale'] + P['oy']
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * wy / n)))), wx / n * 360 - 180

    def poll_firms(self, path):
        """tools/firms.py writes data/firms.json; the node reads it when it changes."""
        try:
            mt = os.path.getmtime(path)
        except OSError:
            if self.S['firms'].get('origin') == 'nasa':
                self.S['firms'] = {'status': 'off', 'origin': None, 'updated': None, 'last_pass': None, 'error': None}
                self.dirty = True
            return
        stale = self.S['firms'].get('updated') and now() - self.S['firms']['updated'] > 3 * 3600_000
        if mt == self.firms_mtime and not stale:
            return
        self.firms_mtime = mt
        try:
            d = json.load(open(path, encoding='utf-8'))
        except (OSError, ValueError) as e:
            self.S['firms'] = {'status': 'error', 'origin': None, 'updated': None, 'last_pass': None, 'error': str(e)}
            self.dirty = True
            return
        stale = now() - d.get('updated', 0) > 3 * 3600_000
        self.S['firms'] = {'status': 'error' if d.get('status') != 'ok' else 'stale' if stale else 'ok', 'origin': 'nasa',
                           'updated': d.get('updated'), 'last_pass': d.get('last_pass'), 'error': d.get('error')}
        self.ingest(d.get('hotspots') or [], 'nasa')
        self.dirty = True

    def ingest(self, lst, origin):
        t, added = now(), 0
        for h in lst:
            if not h or t - h['ts'] > SAT_MAX_AGE or any(x['id'] == h['id'] for x in self.S['hotspots']):
                continue
            p = h if h.get('x') is not None else self.from_latlon(h['lat'], h['lon'])
            if p['x'] < -50 or p['y'] < -50 or p['x'] > self.W + 50 or p['y'] > self.H + 50:
                continue
            hs = dict(h, x=p['x'], y=p['y'], origin=origin, link=None, seen=t)
            self.S['hotspots'].insert(0, hs)
            added += 1
            self.fuse(hs)
        self.S['hotspots'].sort(key=lambda x: -x['ts'])
        return added

    def sat_cue(self, h):
        return ['cue_sat_' + h['conf'], {'s': '%s (%s)' % (h['sat'], h['sensor']), 't': hhmm(h['ts'])}]

    def fuse(self, h):
        """Near a burning fire it confirms it, near an accepted burn it is that burn, near a pending alert
        it is one more cue; anywhere else it becomes an alert. Never escalated by itself."""
        S = self.S
        fires = sorted([f for f in S['fires'] if f['status'] == 'active'], key=lambda f: dist(f, h))
        if fires and dist(fires[0], h) <= self.SAT_NEAR * 1.5:
            f = fires[0]
            h['link'] = {'kind': 'fire', 'id': f['id']}
            f['sat'] = (f.get('sat') or 0) + 1
            f['sat_ts'] = max(f.get('sat_ts') or 0, h['ts'])
            self.audit('system', 'a_sat_fire', {'x': f['id']})
            return
        for b in S['burns']:
            n = by_id(S['nodes'], b['node'])
            if n and b['status'] == 'approved' and b['start'] - 3600_000 <= h['ts'] <= b['end'] + 3600_000 and dist(n, h) <= self.SAT_NEAR:
                h['link'] = {'kind': 'burn', 'id': b['id']}
                return
        for al in S['alerts']:
            if al['status'] == 'pending' and dist(al if al.get('x') is not None else by_id(S['nodes'], al['node']), h) <= self.SAT_NEAR:
                h['link'] = {'kind': 'alert', 'id': al['id']}
                al['cues'].append(self.sat_cue(h))
                if not al['corroborated']:
                    al['corroborated'], al['score'] = True, self.fusion(al['node_score'], al['fwi'], True)
                    if not al.get('escalate_at') and not al.get('source') and al['score'] >= HIGH_CONFIDENCE:
                        al['escalate_at'] = now() + ESCALATE_AFTER_S * 1000
                self.audit('system', 'a_sat_cue', {'x': al['id']})
                return
        if h['conf'] == 'low':
            return
        n2 = self.nearest_node(h)
        zone = self.zone_at(h) or n2['zone']
        a = {'id': 'E%d' % (100 + self.next()), 'node': n2['id'], 'zone': zone, 'ts': now(), 'level': 2, 'source': 'sat', 'hotspot': h['id'],
             'x': h['x'], 'y': h['y'], 'cues': [self.sat_cue(h), ['cue_sat_only', {'d': self.km(dist(n2, h)), 'n': n2['id']}]],
             'node_score': SAT_SCORE[h['conf']], 'fwi': S['weather']['fwi'], 'corroborated': False,
             'score': self.fusion(SAT_SCORE[h['conf']], S['weather']['fwi'], False), 'status': 'pending', 'thumbs': {'cam': '', 'ir': ''},
             'escalate_at': None}
        S['alerts'].insert(0, a)
        h['link'] = {'kind': 'alert', 'id': a['id']}
        n2['level'] = max(n2['level'], 2)
        self.set_zone(zone, max(2, (by_id(S['zones'], zone) or {}).get('level', 0)))
        self.audit('system', 'a_sat_alert', {'x': a['id']})
        self.queue(2, 'rangers', 4, 'fr', 'PyroNet: NIVEAU 2 DÉTECTION SATELLITE (NASA FIRMS), zone ' + self.zone_name(zone, 'fr') + ', près de ' + n2['id'] +
                   '. À vérifier sur Watchtower.', {'ref': zone + ' · ' + n2['id']})

    # ---------- simulator steps (only with --sim): the demo panel's scenarios ----------
    def synth(self, x, y, ts, sat, conf, frp):
        lat, lon = self.to_latlon(x, y)
        viirs = sat not in ('Aqua', 'Terra')
        hr = time.localtime(ts / 1000).tm_hour
        return {'id': 'sim-%s-%d-%d,%d' % (sat, ts, jround(x), jround(y)), 'lat': lat, 'lon': lon, 'x': x, 'y': y, 'ts': ts,
                'sensor': 'VIIRS' if viirs else 'MODIS', 'sat': sat, 'conf': conf, 'frp': frp, 'scan': 0.41 if viirs else 1.1,
                'track': 0.37 if viirs else 1.0, 'dn': 'D' if 7 <= hr < 19 else 'N'}

    def scenario(self, step):
        S = self.S
        if step == 'n07':
            self.packet({'t': 'event', 'node': 'N03', 'score': 82, 'plume': 82, 'heat': 70, 'pm': True, 'neighbour': 'N02'})
        elif step == 'weak':
            self.packet({'t': 'event', 'node': 'N07', 'score': 55, 'pm': True})
        elif step == 'burn':
            self.packet({'t': 'event', 'node': 'N04', 'score': 70, 'plume': 64, 'heat': 40, 'pm': True})
        elif step == 'three':
            made = []
            for fid0 in ('A', 'C', 'B'):
                cur, fid = by_id(S['fires'], fid0), fid0
                if cur and cur['status'] == 'active':
                    continue
                if cur:
                    fid = self.free_fire_id()
                d = self.fire_defs[fid0]
                al = {'id': 'E%d' % (100 + self.next()), 'node': d['node'], 'zone': d['zone'], 'ts': now(), 'level': 3,
                      'cues': [['cue_plume', {'p': 90}], ['cue_pm'], ['cue_drone']], 'node_score': 90, 'fwi': S['weather']['fwi'],
                      'corroborated': True, 'score': self.fusion(90, S['weather']['fwi'], True), 'plume': 90, 'fire': fid,
                      'status': 'confirmed', 'by': 'system', 'done': now(), 'thumbs': {'cam': 'sim:cam:90', 'ir': 'sim:ir:90'}, 'escalate_at': None}
                S['alerts'].insert(0, al)
                made.append(fid)
                self.owners_fire(self.make_fire(fid, d, al['id']))
            for a in S['alerts']:
                if a['status'] == 'pending' and a.get('fire') and (by_id(S['fires'], a['fire']) or {}).get('status') == 'active':
                    a.update(status='confirmed', by='system')
            if made:
                self.audit('system', 'a_auto', {'x': ', '.join(made)})
            if S['drone']['status'] != 'home':
                self.drone_home()
            self.queue(3, 'civil', 3, 'fr', self.civil_text())
        elif step == 'sat':
            t = now()
            lst = [self.synth(1684, 334, t - 2 * 3600_000 - 7 * 60_000, 'NOAA-20', 'nominal', 6.8)]
            a = by_id(S['fires'], 'A')
            if a and a['status'] == 'active':
                lst.append(self.synth(a['x'] + 6, a['y'] - 4, t - 95 * 60_000, 'Suomi NPP', 'high', 24.5))
            self.ingest(lst, 'demo')
            if S['firms'].get('origin') != 'nasa':
                S['firms'] = {'status': 'ok', 'origin': 'demo', 'updated': t, 'last_pass': lst[-1]['ts'], 'error': None}
        elif step == 'silent':
            n = by_id(S['nodes'], 'N05')
            n['silent'], n['last'] = True, now() - 18 * 60_000
        elif step == 'reset':
            self.acc.reset()
            self.S, self.seq, self.busy, self.fail_once = self.initial(), 1, None, {}
            self.refresh_accounts()
        else:
            return False
        self.dirty = True
        return True

    # ---------- clock: countdowns, drone, fire updates, SMS modem ----------
    # ---------- readings ----------
    def heat_at(self, n, ts):
        """How much fire a box sees, 0 to 1 (simulation only): a pending alert's plume, more at a burning fire."""
        e = 0
        for f in self.S['fires']:
            if f.get('node') == n['id'] and f['status'] == 'active' and ts >= f['ts'] - RAMP:
                e = max(e, (0.3 if f.get('phase') == 'contained' else 1) * min(1, max(0, (ts - f['ts'] + RAMP) / RAMP)))
        for a in self.S['alerts']:
            if a['node'] == n['id'] and ts >= a['ts'] and a['status'] in ('pending', 'planned_burn'):
                k = 0.45 if a['status'] == 'planned_burn' else 0.25 + (a.get('plume') or 40) / 250
                e = max(e, k * min(1, max(0, (ts - a['ts']) / RAMP)))
        return e

    def reading(self, n, ts, e):
        """Simulated readings: a quiet day with its daily swing, plus what a fire adds."""
        c, i = ord(n['id'][2]), ts // TM_STEP
        lt = time.localtime(ts / 1000)
        d = math.sin((lt.tm_hour + lt.tm_min / 60 - 9) / 24 * 2 * math.pi)
        def r(k):
            x = math.sin((c * 7 + k) * 12.9898 + i * 78.233) * 43758.5453
            return x - math.floor(x)
        t = 21 + 8 * d + (c % 3) - 1 + (r(1) - .5) * .8 + 6 * e
        return {'pm': round(8 + 3 * d + r(2) * 5 + 320 * e * (.85 + .3 * r(3))),
                'co': round(.35 + .2 * r(4) + 32 * e * (.85 + .3 * r(5)), 1),
                't': round(t, 1), 'rh': round(max(8, 46 - 16 * d + (r(6) - .5) * 4 - 14 * e)),
                'ir': round(min(100, 1 + r(7) * 3 + 90 * e * (.9 + .2 * r(8)))),
                'th': round(t + 5 + 11 * max(0, d) + r(9) * 2 + 240 * e * (.85 + .3 * r(10))),
                'bat': n['battery'], 'rssi': round(n['rssi'] + (r(11) - .5) * 6)}

    def telemetry_init(self, nodes, t):
        """Two hours of history: simulated in --sim, empty until the first packets otherwise."""
        end = t // TM_STEP * TM_STEP
        T = {'step': TM_STEP, 'end': end, 'series': {}}
        for n in nodes:
            s = T['series'][n['id']] = {k: [] for k in METRICS}
            for j in range(TM_KEEP - 1, -1, -1):
                v = self.reading(n, end - j * TM_STEP, 0) if self.sim else None
                for k in METRICS:
                    s[k].append(v[k] if v else None)
            if self.sim:
                n['read'] = {k: v[k] for k in METRICS[:6]}
        return T

    def sample(self, t):
        """Every 30 s, one sample per box: its last readings if it called in lately, else a gap."""
        T, any_ = self.S['telemetry'], False
        guard = 0
        while T['end'] + TM_STEP <= t and guard < TM_KEEP:
            guard += 1
            T['end'] += TM_STEP
            any_ = True
            for n in self.S['nodes']:
                s = T['series'].setdefault(n['id'], {k: [None] * TM_KEEP for k in METRICS})
                quiet = n.get('silent') or T['end'] - n['last'] > 2 * TM_STEP
                if self.sim:
                    v = None if n.get('silent') else self.reading(n, T['end'], self.heat_at(n, T['end']))
                    if v:
                        n['read'] = {k: v[k] for k in METRICS[:6]}
                else:
                    rd = n.get('read') or {}
                    v = None if quiet else dict(rd, bat=n.get('battery'), rssi=n.get('rssi'))
                for k in METRICS:
                    s[k].append(v.get(k) if v else None)
                    del s[k][:-TM_KEEP]
        if T['end'] + TM_STEP <= t:
            T['end'] = t // TM_STEP * TM_STEP
        return any_

    def tick(self):
        S, t = self.S, now()
        S['updated'] = t
        if S['hotspots'] and t - S['hotspots'][-1]['ts'] > SAT_MAX_AGE:
            S['hotspots'] = [h for h in S['hotspots'] if t - h['ts'] <= SAT_MAX_AGE]
            self.dirty = True
        if self.sim:      # simulated sensors keep calling in, except the one that went silent
            import random
            for n in S['nodes']:
                if not n.get('silent') and t - n['last'] > 30000:
                    n['last'] = t - random.randint(0, 2999)
                    self.dirty = True
                # the live reading, every 5 s, before the next 30 s sample is stored
                if not n.get('silent') and t - (n.get('read_ts') or 0) >= 5000:
                    v = self.reading(n, t, self.heat_at(n, t))
                    n['read'], n['read_ts'] = {k: v[k] for k in METRICS[:6]}, t
                    self.dirty = True
        for a in list(S['alerts']):
            if a['status'] == 'pending' and a.get('escalate_at') and t >= a['escalate_at']:
                self.do_confirm({'alert': a['id'], 'auto': True}, 'system')
                self.dirty = True
        d = S['drone']
        if d.get('target') and d['status'] in ('flying', 'returning'):
            dx, dy = d['target']['x'] - d['x'], d['target']['y'] - d['y']
            ln, step = math.hypot(dx, dy), 45
            if ln <= step:
                d['x'], d['y'] = d['target']['x'], d['target']['y']
                if d['status'] == 'flying':
                    d['status'] = 'hover'
                    al = by_id(S['alerts'], d['target'].get('alert'))
                    if al and al['status'] == 'pending':
                        al['cues'].append(['cue_drone'])
                        al['drone'] = 'flames'
                else:
                    d['status'], d['target'] = 'home', None
            else:
                d['x'] += dx / ln * step
                d['y'] += dy / ln * step
            self.dirty = True
        if S['next_update'] and t >= S['next_update']:
            for f in self.burning():
                f['growth'] = min(1.6, f['growth'] + 0.04)
                f['spread'] = self.spread(f)
                if f['arrival'] is not None and f['arrival'] > 1:
                    f['arrival'] -= 1
            S['held'] += len(self.burning())          # nothing changed in level or direction: no repeat SMS
            S['next_update'] = t + UPDATE_EVERY_S * 1000
            self.dirty = True
        if self.sample(t):
            self.dirty = True
        if self.cam_clips(t):
            self.dirty = True
        if self.modem(t):
            self.dirty = True
        before = json.dumps(S['tests'])
        self.run_tests(t)
        if json.dumps(S['tests']) != before:
            self.dirty = True

    def modem(self, t):
        """One message at a time, highest priority first. Simulated: 1.5 s to send, 2.5 s to the delivery report;
        the first owner SMS of a confirmed fire fails once to show the retry."""
        ch = False
        if self.busy:
            if t < self.busy['until']:
                return False
            m = by_id(self.S['messages'], self.busy['m'])
            self.busy, ch = None, True
            if m and m.get('failFirst') and not self.fail_once.get(m['id']):
                self.fail_once[m['id']] = True
                m.update(status='failed', retry_at=t + 5000)
            elif m:
                m.update(status='sent', sent=t, deliver_at=t + 2500)
                print('SMS %s to %s x%d [%s]: %s' % (m['id'], m['to'], m['count'], m['lang'], m['text']), flush=True)
        for m in self.S['messages']:
            if m['status'] == 'sent' and m.get('deliver_at') and t >= m['deliver_at']:
                m['status'], ch = 'delivered', True
            if m['status'] == 'failed' and t >= m.get('retry_at', 0):
                m['status'], ch = 'queued', True
        q = sorted([m for m in self.S['messages'] if m['status'] == 'queued'], key=lambda m: (-m['prio'], m['ts']))
        if q:
            q[0]['status'] = 'sending'
            q[0]['tries'] += 1
            self.busy = {'m': q[0]['id'], 'until': t + 1500}
            ch = True
        return ch

    # ---------- what each role receives ----------
    def base(self):
        S = self.S
        return {'v': 1, 'mode': S['mode'], 'updated': S['updated'], 'weather': S['weather'], 'zones': S['zones'], 'hamlets': S['hamlets'],
                'roads': S['roads'], 'peaks': S['peaks'], 'base': S['base'], 'central': S['central'],
                'drone': {'x': S['central']['x'], 'y': S['central']['y'], 'status': 'home', 'target': None}, 'siren': False,
                'alerts': [], 'fires': [], 'hotspots': [], 'nodes': [], 'messages': [], 'resident': [], 'burns': [], 'reports': [],
                'parcels': [], 'tests': [], 'audit': [], 'firms': {'status': 'off'}, 'held': 0, 'next_update': None, 'users': [], 'accounts': [], 'telemetry': None,
                'cameras': []}

    def owner_view(self, acc):
        S, v = self.S, self.base()
        mine = [p for p in S['parcels'] if p['owner'] == acc['id']]

        def near(p, px):
            return any(poly_dist(p, q['poly']) <= px for q in mine)
        v['parcels'] = mine
        v['users'] = [self.acc.public(acc)]
        v['me'] = {'phone': acc.get('phone'), 'sms_lang': 'fr' if acc.get('sms_lang') == 'fr' else 'ar', 'max_contacts': MAX_CONTACTS,
                   'contacts': [pick(c, ['id', 'name', 'phone', 'lang']) for c in acc.get('contacts') or []]}
        ids = {n['id'] for n in S['nodes'] if near(n, self.OWNER_SEE)}
        for q in mine:      # the closest sensor to each parcel, even when farther
            c = poly_centre(q['poly'])
            ids.add(min(S['nodes'], key=lambda n: (poly_dist(n, q['poly']), dist(n, c)))['id'])
        v['nodes'] = [pick(n, ['id', 'zone', 'x', 'y', 'level', 'last', 'silent']) for n in S['nodes'] if n['id'] in ids]
        v['fires'] = [pick(f, ['id', 'zone', 'x', 'y', 'status', 'phase', 'ts', 'spread']) for f in S['fires'] if f['status'] == 'active' and near(f, self.OWNER_SEE)]
        al = []
        for a in S['alerts']:
            n = a if a.get('x') is not None else by_id(S['nodes'], a['node'])
            if a['status'] == 'pending' and n and near(n, self.OWNER_NEAR):
                al.append({'id': a['id'], 'zone': a['zone'], 'ts': a['ts'], 'status': a['status'], 'x': n['x'], 'y': n['y'], 'node': a['node']})
        v['alerts'] = al
        v['burns'] = [pick(b, ['id', 'parcel', 'zone', 'node', 'by', 'ts', 'start', 'end', 'note', 'status', 'decided_at', 'reason', 'reason_code'])
                      for b in S['burns'] if b['by'] == acc['id']]
        reps = []
        for r in S['reports']:
            if r['by'] != acc['id']:
                continue
            a, o = by_id(S['alerts'], r['alert']), pick(r, ['id', 'ts', 'kind', 'parcel', 'x', 'y', 'note'])
            o['status'] = 'closed' if not a else {'pending': 'checking', 'confirmed': 'confirmed', 'planned_burn': 'burn'}.get(a['status'], 'rejected')
            o['done'] = a.get('done') if a else None
            reps.append(o)
        v['reports'] = reps
        v['messages'] = [pick(m, ['id', 'ts', 'prio', 'to', 'lang', 'text', 'status', 'direct']) for m in S['messages']
                         if m['to'] == 'owner' and acc['id'] in (m.get('owners') or [])]
        # the lookout camera when it covers their land; only the clips of what happened near them
        v['cameras'] = [dict(c, clips=[k for k in c['clips'] if near(k, self.OWNER_SEE)]) for c in S.get('cameras') or [] if self.owner_cam(acc, c)]
        return v

    def view(self, acc):
        if acc['role'] == 'owner':
            return self.owner_view(acc)
        if acc['role'] == 'admin':
            v = self.base()
            v.update(parcels=self.S['parcels'], users=self.S['users'],
                     accounts=[self.acc.admin(a, a['id'] in self.online) for a in self.acc.list])
            # the accounts desk sees what happens to accounts, not the operations (separation of duties)
            v['audit'] = [e for e in self.S['audit'] if e['act'] in ACC_ACTS][:200]
            return v
        v = dict(self.S)
        v['accounts'] = []
        # who signed in, when, and what happened to accounts is for the administrator only
        v['audit'] = [e for e in self.S['audit'] if e['act'] not in ACC_ACTS]
        if acc['role'] != 'tech':
            v['telemetry'] = None     # two hours of readings: only the technician's screen needs them
        return v
