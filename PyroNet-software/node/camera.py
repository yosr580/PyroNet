"""Lookout camera: an ESP32-CAM serving MJPEG, recorded and relayed by the central node.

The camera takes one viewer at a time, so the node holds that one connection and:
  - keeps the latest frame and relays it to every screen that opens the live view (/cam/<id>/live),
  - stores one frame every `every_s` seconds, kept `keep_h` hours (rec/<day>/<ms>.jpg),
  - stores one frame a second for every open clip (clips/<clip id>/<ms>.jpg), including the minute
    before the alert, which it keeps in memory for this, and keeps clips `clip_days` days,
  - answers /cam/<id>/frame?at=<ms> with the stored frame nearest to that moment.
Standard library only. On the ESP32 the same job is an SD card, esp_http_client and esp_http_server.
"""
import asyncio, bisect, collections, os, shutil, time
from urllib.parse import urlsplit

MAX_FRAME = 1_000_000          # a VGA JPEG is 20-60 kB; anything this big is not a frame
MAX_VIEWERS = 8


def now():
    return int(time.time() * 1000)


class Recorder:
    def __init__(self, node, cfg, folder):
        self.node, self.cfg, self.id = node, cfg, cfg['id']
        self.every = int(cfg.get('every_s', 5)) * 1000
        self.keep = int(cfg.get('keep_h', 24)) * 3600_000
        self.dir = os.path.join(folder, 'cam', self.id)
        self.rec_dir, self.clip_dir = os.path.join(self.dir, 'rec'), os.path.join(self.dir, 'clips')
        os.makedirs(self.rec_dir, exist_ok=True)
        os.makedirs(self.clip_dir, exist_ok=True)
        self.latest = None                                      # (ts, jpeg)
        self.pre = collections.deque(maxlen=75)                 # one frame a second, the last 75 s
        self.viewers = set()
        self.new_frame = asyncio.Event()
        self.last_rec = self.last_pre = 0
        self.clip_last = {}                                     # clip id -> ts of its last stored frame
        self.rec, self.clips = [], {}                           # stored frame times
        self.scan()

    # ---------- what is on disk ----------
    def scan(self):
        for day in sorted(os.listdir(self.rec_dir)):
            for f in os.listdir(os.path.join(self.rec_dir, day)):
                if f.endswith('.jpg') and f[:-4].isdigit():
                    self.rec.append(int(f[:-4]))
        self.rec.sort()
        for cid in os.listdir(self.clip_dir):
            fs = sorted(int(f[:-4]) for f in os.listdir(os.path.join(self.clip_dir, cid)) if f.endswith('.jpg') and f[:-4].isdigit())
            if fs:
                self.clips[cid] = fs

    def rec_path(self, ts):
        return os.path.join(self.rec_dir, time.strftime('%Y%m%d', time.localtime(ts / 1000)), '%d.jpg' % ts)

    def write(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)

    def frame_at(self, at):
        """The stored frame nearest to `at`: (path, ts), or None when nothing was recorded near then."""
        best = None
        i = bisect.bisect_left(self.rec, at)
        for j in (i - 1, i):
            if 0 <= j < len(self.rec) and abs(self.rec[j] - at) <= 2 * self.every:
                if best is None or abs(self.rec[j] - at) < abs(best[1] - at):
                    best = (self.rec_path(self.rec[j]), self.rec[j])
        for cid, fs in self.clips.items():
            if not fs or at < fs[0] - 5000 or at > fs[-1] + 5000:
                continue
            i = bisect.bisect_left(fs, at)
            for j in (i - 1, i):
                if 0 <= j < len(fs) and abs(fs[j] - at) <= 5000 and (best is None or abs(fs[j] - at) < abs(best[1] - at)):
                    best = (os.path.join(self.clip_dir, cid, '%d.jpg' % fs[j]), fs[j])
        return best

    def segments(self):
        """Stretches of continuous recording, for the timeline (a gap is more than 3 frames missed)."""
        seg = []
        for ts in self.rec:
            if seg and ts - seg[-1][1] <= 3 * self.every:
                seg[-1][1] = ts
            else:
                seg.append([ts, ts])
        return seg[-60:]

    # ---------- frames from the camera ----------
    def on_frame(self, jpeg):
        t = now()
        self.latest = (t, jpeg)
        self.new_frame.set()
        self.new_frame = asyncio.Event()
        if t - self.last_pre >= 1000:
            self.pre.append((t, jpeg))
            self.last_pre = t
        if t - self.last_rec >= self.every:
            self.write(self.rec_path(t), jpeg)
            self.rec.append(t)
            self.last_rec = t
        cam = self.cam()
        for c in (cam or {}).get('clips') or []:
            if c['to'] is not None and t > c['to']:
                continue
            if c['id'] not in self.clip_last:          # a new clip: the minute before it, from memory
                for ts, f in self.pre:
                    if ts >= c['from']:
                        self.write(os.path.join(self.clip_dir, c['id'], '%d.jpg' % ts), f)
                        self.clips.setdefault(c['id'], []).append(ts)
                self.clip_last[c['id']] = self.pre[-1][0] if self.pre else 0
            if t - self.clip_last[c['id']] >= 1000:
                self.write(os.path.join(self.clip_dir, c['id'], '%d.jpg' % t), jpeg)
                self.clips.setdefault(c['id'], []).append(t)
                self.clip_last[c['id']] = t

    def cam(self):
        for c in self.node.S.get('cameras') or []:
            if c['id'] == self.id:
                return c
        return None

    async def run(self):
        """Keep the camera connected; on any failure wait and try again."""
        u = urlsplit(self.cfg['url'])
        while True:
            try:
                r, w = await asyncio.wait_for(asyncio.open_connection(u.hostname, u.port or 80), 5)
                w.write(('GET %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n' % (u.path or '/', u.netloc)).encode())
                await w.drain()
                status = await asyncio.wait_for(r.readline(), 5)
                if b' 200' not in status:
                    raise ConnectionError('camera answered %r' % status[:40])
                head = await self.headers(r)
                ctype = head.get('content-type', '')
                if 'boundary=' not in ctype:
                    raise ConnectionError('not an MJPEG stream')
                boundary = ('--' + ctype.split('boundary=', 1)[1].strip().strip('"').lstrip('-')).encode()
                while True:
                    line = await asyncio.wait_for(r.readline(), 10)
                    if not line:
                        raise ConnectionError('stream ended')
                    if not line.strip().lstrip(b'-').startswith(boundary.lstrip(b'-')):
                        continue
                    part = await self.headers(r)
                    n = int(part.get('content-length') or 0)
                    if n:
                        if n > MAX_FRAME:
                            raise ConnectionError('frame too big')
                        data = await asyncio.wait_for(r.readexactly(n), 10)
                    else:
                        data = await asyncio.wait_for(r.readuntil(b'\xff\xd9'), 10)
                    if data[:2] == b'\xff\xd8':
                        self.on_frame(data)
            except (OSError, ConnectionError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError) as e:
                print('camera %s: %s' % (self.id, e), flush=True)
                try:
                    w.close()
                except Exception:
                    pass
                await asyncio.sleep(5)

    @staticmethod
    async def headers(r):
        h = {}
        while True:
            line = await asyncio.wait_for(r.readline(), 10)
            if line in (b'\r\n', b'\n', b''):
                return h
            k, _, v = line.decode('latin-1').partition(':')
            h[k.strip().lower()] = v.strip()

    # ---------- housekeeping: old frames go, the screens learn what is stored ----------
    async def keeper(self):
        while True:
            try:
                self.tidy(now())
            except OSError as e:
                print('camera %s tidy: %s' % (self.id, e), flush=True)
            await asyncio.sleep(15)

    def tidy(self, t):
        cut = t - self.keep
        while self.rec and self.rec[0] < cut:
            try:
                os.remove(self.rec_path(self.rec.pop(0)))
            except OSError:
                pass
        for day in os.listdir(self.rec_dir):          # empty days
            p = os.path.join(self.rec_dir, day)
            if os.path.isdir(p) and not os.listdir(p):
                os.rmdir(p)
        cam = self.cam()
        if not cam:
            return
        alive = {c['id'] for c in cam['clips']}
        for cid in list(self.clips):                  # clips the node has let go of (older than clip_days)
            if cid not in alive:
                shutil.rmtree(os.path.join(self.clip_dir, cid), ignore_errors=True)
                del self.clips[cid]
                self.clip_last.pop(cid, None)
        online = bool(self.latest and t - self.latest[0] < 10_000)
        rec, last = self.segments(), self.latest[0] if self.latest else None
        for c in cam['clips']:
            c['n'] = len(self.clips.get(c['id']) or [])
        if (cam['online'], cam['rec'], cam['last'] and cam['last'] // 15000) != (online, rec, last and last // 15000):
            cam['online'], cam['rec'], cam['last'] = online, rec, last
            self.node.dirty = True

    # ---------- the live view: one stream from the camera, as many screens as want it ----------
    async def live(self, writer):
        if len(self.viewers) >= MAX_VIEWERS:
            return False
        writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=frame\r\n'
                     b'Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n')
        self.viewers.add(writer)
        try:
            sent = 0
            while True:
                if not self.latest or self.latest[0] == sent:
                    await asyncio.wait_for(self.new_frame.wait(), 15)
                    continue
                ts, f = self.latest
                writer.write(b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\nX-Frame-Ts: %d\r\n\r\n' % (len(f), ts) + f + b'\r\n')
                await writer.drain()          # a slow screen skips frames instead of piling them up
                sent = ts
        except (ConnectionError, OSError, asyncio.TimeoutError):
            pass
        finally:
            self.viewers.discard(writer)
            writer.close()
        return True
