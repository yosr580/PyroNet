"""PyroNet central node, PC reference version.

Serves the Watchtower dashboard and speaks the README contract over /ws, so the screens run against
a real backend instead of demo.js. The firmware team can port it module by module:

  wsnet.py     HTTP + WebSocket          ->  esp_http_server, httpd_ws
  accounts.py  hashes, tokens, lockout   ->  mbedTLS PBKDF2, hardware RNG, NVS / LittleFS
  core.py      state, rules, views       ->  the node's main loop
  node.py      sessions, deltas, clock   ->  the node's main loop
  radio port   JSON lines on TCP         ->  the LoRa receiver

Usage (from C:\\sight):
  python node/node.py --sim                       sensors simulated, http://<pc>:8000/
  python node/node.py --sim --tls                 https://<pc>:8443/ with the certificate from tools/serve_https.py
  python node/sim.py n07                          send a scenario step (see sim.py)
Options: --host 127.0.0.1 to stay on this PC, --fresh to forget alerts and fires, --data <folder>.
"""
import argparse, asyncio, json, os, ssl, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from core import Node, now        # noqa: E402

LOGIN_DELAY = 0.4          # every sign-in answer takes at least this long, right or wrong


def jd(x):
    return json.dumps(x, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


class Conn:
    def __init__(self, ws):
        self.ws, self.token, self.user, self.last = ws, None, None, None


class Server:
    def __init__(self, node, web):
        self.node, self.web, self.conns = node, web, set()
        self.saved_at, self.unsaved = 0, False

    # ---------- sending ----------
    async def send(self, c, msg):
        await c.ws.send(json.dumps(msg, ensure_ascii=False, separators=(',', ':')))

    async def snapshot(self, c, acc):
        self.node.online = {x.user['id'] for x in self.conns if x.token and x.user}
        v = self.node.view(acc)
        c.last = {k: (jd(x), json.loads(jd(x))) for k, x in v.items()}      # a copy: the live state keeps changing
        await self.send(c, {'type': 'snapshot', 'state': v})

    @staticmethod
    def diff(key, old, new):
        """Messages that turn the screen's copy of one key into the new value: upsert/remove for lists of
        items with ids when the screen's way of applying them gives the same order, else one 'set'."""
        if old is None or not isinstance(new, list) or not isinstance(old[1], list):
            return [{'type': 'set', 'key': key, 'value': new}]
        o, n = old[1], new
        ids_o = [x.get('id') if isinstance(x, dict) else None for x in o]
        ids_n = [x.get('id') if isinstance(x, dict) else None for x in n]
        if None in ids_o or None in ids_n or len(set(ids_o)) != len(ids_o) or len(set(ids_n)) != len(ids_n):
            return [{'type': 'set', 'key': key, 'value': new}]
        old_by = {x['id']: jd(x) for x in o}
        ops, model = [], list(ids_o)
        for i in ids_o:
            if i not in ids_n:
                ops.append({'type': 'remove', 'coll': key, 'id': i})
                model.remove(i)
        for x in reversed(n):          # the screen puts a new item first, a changed one stays in place
            j = jd(x)
            if old_by.get(x['id']) != j:
                ops.append({'type': 'upsert', 'coll': key, 'item': x})
                if x['id'] not in model:
                    model.insert(0, x['id'])
        if model != ids_n or len(ops) > max(4, len(n)):
            return [{'type': 'set', 'key': key, 'value': new}]
        return ops

    async def push(self):
        """After any change: each session gets its new rights, or its view's changes."""
        self.node.online = {c.user['id'] for c in self.conns if c.token and c.user}
        for c in list(self.conns):
            if not c.token:
                continue
            acc, exp = self.node.acc.session(c.token)
            if not acc:          # disabled, reset or expired meanwhile
                c.token, c.user, c.last = None, None, None
                await self.send(c, {'type': 'auth_required'})
                continue
            pub = self.node.acc.public(acc)
            if pub != c.user:
                c.user = pub
                await self.send(c, {'type': 'session', 'token': c.token, 'exp': exp, 'user': pub})
            if c.last is None:
                await self.snapshot(c, acc)
                continue
            v = self.node.view(acc)
            for k, x in v.items():
                if k == 'updated':
                    continue
                j = jd(x)
                old = c.last.get(k)
                if old and old[0] == j:
                    continue
                for m in self.diff(k, old, json.loads(j)):
                    await self.send(c, m)
                c.last[k] = (j, json.loads(j))

    def changed(self):
        self.node.dirty = True

    def kick(self):
        """From the hardware link: push the changes soon, at most 4 times a second."""
        if getattr(self, '_kicked', False):
            return
        self._kicked = True

        async def later():
            await asyncio.sleep(0.25)
            self._kicked = False
            if self.node.dirty:
                await self.flush()
        asyncio.ensure_future(later())

    # ---------- PyroNet hardware: field camera images and sensor history (response team, technicians) ----------
    def field_http(self, path, q):
        """/cam/FIELD.jpg, /cam/still/<alert>.jpg, /field/history.json, /field/history.csv, all with ?k=<token>.
        Returns (code, body, content type[, download name]) or None when the path is not one of these."""
        hw_img = path.endswith('.jpg') and path.startswith('/cam/') and path.count('/') in (2, 3) and \
            (path.count('/') == 2 or path.startswith('/cam/still/'))
        if not (hw_img or path.startswith('/field/')):
            return None
        acc, _ = self.node.acc.session(q.get('k') or q.get('token'))
        if not acc or acc['role'] in ('owner', 'admin'):
            return (403, b'sign in', 'text/plain; charset=utf-8')
        link = self.node.link
        if path.startswith('/field/'):
            return self.history(path, q, link)
        img = None
        if link and path.startswith('/cam/still/'):
            img = link.stills.get(path[len('/cam/still/'):-4])
        elif link:
            x = link.image(path[len('/cam/'):-4])
            img = x[0] if x else None
        if not img:
            return (404, b'no image', 'text/plain; charset=utf-8')
        return (200, img, 'image/jpeg')

    def history(self, path, q, link):
        """/field/history.json?node=1&from=<ms>&to=<ms>&max=600 (charts) and /field/history.csv (download)."""
        log = link.log if link else None
        if not log:
            return (404, b'no sensor log', 'text/plain; charset=utf-8')

        def arg(k, d):
            try:
                return int(q.get(k) or d)
            except (TypeError, ValueError):
                return d
        t1 = arg('to', now())
        t0 = arg('from', t1 - 3600 * 1000)
        nid = arg('node', 0)
        if path == '/field/history.csv':
            name = 'pyronet_field_%s_%s.csv' % (('node%d' % nid) if nid else 'all', time.strftime('%Y%m%d_%H%M', time.localtime(t1 / 1000)))
            return (200, log.csv_text(nid, t0, t1).encode('utf-8'), 'text/csv; charset=utf-8', name)
        if path == '/field/history.json':
            from sensor_log import COLS
            nid = nid or (log.nodes() or [0])[0]
            body = {'node': nid, 'nodes': log.nodes(), 'from': t0, 'to': t1, 'cols': COLS, 'n': len(log.select(nid, t0, t1)),
                    'rows': log.series(nid, t0, t1, max(50, min(2000, arg('max', 600))))}
            return (200, json.dumps(body, separators=(',', ':')).encode('utf-8'), 'application/json')
        return (404, b'unknown', 'text/plain; charset=utf-8')

    # ---------- one screen ----------
    async def on_socket(self, ws):
        c = Conn(ws)
        self.conns.add(c)
        try:
            while True:
                raw = await ws.recv()
                if raw is None:
                    break
                try:
                    m = json.loads(raw)
                    assert isinstance(m, dict)
                except (ValueError, AssertionError):
                    continue
                await self.on_message(c, m)
                if self.node.dirty:
                    await self.flush()
        finally:
            self.conns.discard(c)
            if c.token and c.user:          # last seen: when their last screen closed
                self.node.acc.seen(c.user['id'], force=True)
                self.changed()

    async def on_message(self, c, m):
        node, typ = self.node, m.get('type')
        if typ == 'login':
            t0 = time.monotonic()
            name, acc, ok = await asyncio.get_running_loop().run_in_executor(None, node.acc.check, m.get('username'), m.get('password'))
            await asyncio.sleep(max(0, LOGIN_DELAY - (time.monotonic() - t0)))
            r = node.acc.login(name, acc, ok)
            if r.pop('lock', None):          # repeated wrong passwords: the administrator sees it
                node.audit('system', 'a_locked', {'x': name[:32]})
                self.changed()
            if r['type'] != 'session':
                await self.send(c, r)
                return
            c.token, c.user = r['token'], r['user']
            node.audit(acc['id'], 'a_login')
            node.refresh_accounts()
            self.changed()
            await self.send(c, r)
            await self.snapshot(c, acc)
            return
        if typ == 'resume':
            acc, exp = node.acc.session(m.get('token'))
            if not acc:
                await self.send(c, {'type': 'auth_required'})
                return
            c.token, c.user = m['token'], node.acc.public(acc)
            node.acc.seen(acc['id'])
            self.changed()
            await self.send(c, {'type': 'session', 'token': c.token, 'exp': exp, 'user': c.user})
            await self.snapshot(c, acc)
            return
        if typ == 'logout':
            uid = node.acc.logout(m.get('token'))
            if uid:
                node.acc.seen(uid, force=True)
                node.audit(uid, 'a_logout')
                self.changed()
            if m.get('token') == c.token:
                c.token, c.user, c.last = None, None, None
            return
        # every other action: the user comes from the token, never from the message
        tk = m.get('token')
        if not node.acc.session(tk)[0]:
            await self.send(c, {'type': 'auth_required'})
            return
        node.acc.seen(node.acc.session(tk)[0]['id'])
        r = node.act(m, tk)
        req = m.get('req')
        if r is False:
            await self.send(c, dict({'type': 'denied'}, **({'req': req} if req is not None else {})))
        elif req is not None:
            await self.send(c, dict(r, type='reply', req=req))

    # ---------- clock and saving ----------
    async def flush(self):
        await self.push()
        self.node.dirty = False
        self.unsaved = True
        self.save_soon()

    def save_soon(self):
        """Written to flash at most every 2 s, and never left behind for longer."""
        if self.unsaved and time.monotonic() - self.saved_at > 2:
            self.node.save()
            self.saved_at, self.unsaved = time.monotonic(), False

    async def clock(self, firms_path):
        n = 0
        while True:
            await asyncio.sleep(1 - (time.time() % 1))
            try:
                self.node.tick()
                if n % 10 == 0:
                    self.node.poll_firms(firms_path)
                n += 1
                if self.node.dirty:
                    await self.flush()
                self.save_soon()
            except Exception as e:          # one bad tick must not stop the node
                print('tick error:', repr(e), flush=True)

    # ---------- camera images: /cam/<id>/live and /cam/<id>/frame?at=<ms>, for a signed-in screen ----------
    async def on_http(self, method, path, q, headers, writer):
        from wsnet import http_reply
        r = self.field_http(path, q)
        if r:
            extra = 'Content-Disposition: attachment; filename="%s"\r\n' % r[3] if len(r) > 3 else ''
            await http_reply(writer, r[0], 'OK' if r[0] == 200 else 'Error', b'' if method == 'HEAD' else r[1], r[2], extra)
            return True
        parts = path.strip('/').split('/')
        if len(parts) != 3 or parts[0] != 'cam':
            return False
        acc = self.node.acc.session(q.get('token'))[0]
        cam = self.node.cam_allowed(acc, parts[1])
        if not cam:
            await http_reply(writer, 403, 'Forbidden', b'forbidden')
            return True
        rec = self.node.recorders.get(cam['id'])
        if not rec:                                      # simulated: the screen draws it
            await http_reply(writer, 404, 'Not Found', b'no camera')
            return True
        if parts[2] == 'live':
            if not rec.latest:
                await http_reply(writer, 503, 'Service Unavailable', b'camera offline')
            elif not await rec.live(writer):
                await http_reply(writer, 503, 'Service Unavailable', b'too many viewers')
            return True
        if parts[2] == 'frame':
            try:
                at = int(q.get('at') or 0)
            except ValueError:
                at = 0
            if at <= 0 or acc['role'] == 'owner' and not self.owner_may(acc, cam, at):
                await http_reply(writer, 403 if at > 0 else 400, 'Forbidden' if at > 0 else 'Bad Request', b'no')
                return True
            hit = rec.frame_at(at)
            if not hit:
                await http_reply(writer, 404, 'Not Found', b'nothing recorded then')
                return True
            with open(hit[0], 'rb') as f:
                body = f.read()
            await http_reply(writer, 200, 'OK', b'' if method == 'HEAD' else body, 'image/jpeg',
                             'X-Frame-Ts: %d\r\n' % hit[1])
            return True
        await http_reply(writer, 404, 'Not Found', b'not found')
        return True

    def owner_may(self, acc, cam, at):
        """A landowner scrolls back over the last day, and further only inside the clips of what happened near them."""
        if at >= now() - cam.get('keep_h', 24) * 3600_000:
            return True
        mine = self.node.owner_view(acc).get('cameras') or []
        c = next((x for x in mine if x['id'] == cam['id']), None)
        return bool(c) and any(k['from'] - 5000 <= at <= (k['to'] or now()) + 5000 for k in c['clips'])

    # ---------- radio (LoRa receiver stand-in): one JSON packet per line ----------
    async def on_radio(self, reader, writer):
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                try:
                    p = json.loads(line)
                except ValueError:
                    writer.write(b'{"ok":false,"error":"json"}\n')
                    continue
                if p.get('t') == 'sim':
                    ok = self.node.sim and self.node.scenario(p.get('step'))
                    err = None if ok else ('not_sim' if not self.node.sim else 'unknown_step')
                else:
                    ok = self.node.packet(p)
                    err = None if ok else 'unknown_node'
                writer.write((json.dumps({'ok': bool(ok), 'error': err}) + '\n').encode())
                await writer.drain()
                if self.node.dirty:
                    await self.flush()
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()


async def main():
    ap = argparse.ArgumentParser(description='PyroNet central node (PC reference)')
    ap.add_argument('--host', default='0.0.0.0', help='0.0.0.0 for phones on the local network, 127.0.0.1 for this PC only')
    ap.add_argument('--port', type=int, default=None, help='default 8000, or 8443 with --tls')
    ap.add_argument('--tls', action='store_true', help='HTTPS with certs/server.crt (made by tools/serve_https.py)')
    ap.add_argument('--sim', action='store_true', help='simulated sensors, and scenario steps from sim.py')
    ap.add_argument('--radio-port', type=int, default=8766, help='radio packets, always on 127.0.0.1')
    ap.add_argument('--fresh', action='store_true', help='start with no alerts, fires or messages')
    ap.add_argument('--data', default=os.path.join(HERE, 'data'), help='where accounts, sessions, state and audit are kept')
    ap.add_argument('--web', default=os.path.join(ROOT, 'watchtower'))
    ap.add_argument('--mqtt', default='127.0.0.1:1883', help='broker of the PyroNet ESP32 hardware ("off" = no hardware link)')
    ap.add_argument('--map', default='1=N07', help='PyroNet node id = Watchtower sensor id, comma separated (1=N07,2=N06)')
    ap.add_argument('--all-nodes', action='store_true', help='keep every sensor of site.json, not only the linked ones')
    a = ap.parse_args()
    for f in (sys.stdout, sys.stderr):      # Arabic SMS in a Windows console
        try:
            f.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass
    os.makedirs(a.data, exist_ok=True)
    node = Node(a.data, os.path.join(HERE, 'site.json'), sim=a.sim, fresh=a.fresh)
    srv = Server(node, a.web)
    if not a.sim and a.mqtt != 'off':          # the PyroNet ESP32 hardware over MQTT
        from pyronet_link import FieldLink
        from sensor_log import SensorLog
        mapping = {int(k): v.strip() for k, v in (x.split('=') for x in a.map.split(',') if '=' in x)}
        host, _, mport = a.mqtt.partition(':')
        node.link = FieldLink(node, host, int(mport or 1883), mapping)
        node.link.log = SensorLog(os.path.join(a.data, 'field'))
        if not a.all_nodes:          # the prototype: only the sensors that really exist
            keep = set(mapping.values())
            node.S['nodes'] = [n for n in node.S['nodes'] if n['id'] in keep]
        for n in node.S['nodes']:
            if n['id'] in mapping.values():
                n.update(battery=None, fw='pyronet', model='PyroNet field node')
    from wsnet import make_handler
    ctx = None
    if a.tls:
        crt, key = os.path.join(ROOT, 'certs', 'server.crt'), os.path.join(ROOT, 'certs', 'server.key')
        if not os.path.exists(crt):
            sys.exit('No certificate yet: run python tools/serve_https.py once to make it.')
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, key)
    port = a.port or (8443 if a.tls else 8000)
    # the lookout camera: recorded and relayed when site.json gives its stream and the sensors are real
    tasks = []
    if not a.sim:
        from camera import Recorder
        for d in node.cam_defs:
            if d.get('url'):
                rec = node.recorders[d['id']] = Recorder(node, d, a.data)
                tasks += [asyncio.ensure_future(rec.run()), asyncio.ensure_future(rec.keeper())]
                print('Camera %s: %s' % (d['id'], d['url']), flush=True)
    web = await asyncio.start_server(make_handler(a.web, srv.on_socket, routes=srv.on_http), a.host, port, ssl=ctx)
    if node.link:
        node.link.start(asyncio.get_running_loop(), srv.kick)
    radio = await asyncio.start_server(srv.on_radio, '127.0.0.1', a.radio_port)
    print('PyroNet node: %s://%s:%d/  (%s, data in %s)' % ('https' if a.tls else 'http', a.host, port,
                                                           'simulated sensors' if a.sim else 'waiting for radio packets', a.data), flush=True)
    print('Radio packets on 127.0.0.1:%d' % a.radio_port, flush=True)
    async with web, radio:
        await srv.clock(os.path.join(a.web, 'data', 'firms.json'))


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
