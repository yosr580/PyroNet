"""Field sensor history for the technicians: every frame of every PyroNet field node, all sensors.

  - kept in memory for KEEP_H hours (the Field page charts read it through /field/history.json)
  - appended to daily CSV files data/field/field_YYYYMMDD.csv (full data, opened in a spreadsheet or
    downloaded from the page through /field/history.csv); the last KEEP_H hours are reloaded at start
"""
import csv
import io
import os
import time
from collections import deque

KEEP_H = 24
COLS = ['t', 'node', 'S', 'sNode', 'level', 'T', 'RH', 'VPD', 'P', 'MQ2', 'MQ4', 'MQ5', 'MQ7',
        'flame', 'camProb', 'rssi', 'via', 'cal', 'lost']
MAX_RESP = 600                       # points per node sent to a chart (bucket means beyond that)


def _num(v):
    try:
        if v is None or v == '':
            return None
        x = float(v)
        return int(x) if x.is_integer() else x
    except (TypeError, ValueError):
        return None


def row_of(nid, f, t):
    mq = f.get('mq') or {}
    cues = f.get('cues') or {}
    return [t, nid, f.get('S'), f.get('sNode'), f.get('level'), f.get('t'), f.get('rh'), f.get('vpd'), f.get('p'),
            mq.get('MQ2'), mq.get('MQ4'), mq.get('MQ5'), mq.get('MQ7'), 1 if cues.get('flame') else 0,
            f.get('camProb'), f.get('rssi'), 1 if str(f.get('via', '')).upper() == 'WIFI' else 0,
            1 if f.get('calibrating') else 0, f.get('lost')]


class SensorLog:
    def __init__(self, folder):
        self.folder = folder
        self.rows = {}                                   # node id -> deque of rows
        os.makedirs(folder, exist_ok=True)
        self._load()

    def _file(self, t_ms):
        return os.path.join(self.folder, time.strftime('field_%Y%m%d.csv', time.localtime(t_ms / 1000)))

    def _load(self):
        since = (time.time() - KEEP_H * 3600) * 1000
        for name in sorted(os.listdir(self.folder))[-2:]:
            if not (name.startswith('field_') and name.endswith('.csv')):
                continue
            try:
                with open(os.path.join(self.folder, name), newline='') as fh:
                    rd = csv.reader(fh)
                    head = next(rd, None)
                    if head != COLS:
                        continue
                    for r in rd:
                        v = [_num(x) for x in r]
                        if v[0] and v[0] >= since:
                            v[0], v[1] = int(v[0]), int(v[1])
                            self._keep(v)
            except OSError:
                pass

    def _keep(self, r):
        d = self.rows.setdefault(r[1], deque())
        d.append(r)
        cut = r[0] - KEEP_H * 3600 * 1000
        while d and d[0][0] < cut:
            d.popleft()

    def add(self, nid, f, t):
        r = row_of(nid, f, t)
        self._keep(r)
        path = self._file(t)
        try:
            new = not os.path.exists(path)
            with open(path, 'a', newline='') as fh:
                w = csv.writer(fh)
                if new:
                    w.writerow(COLS)
                w.writerow(['' if x is None else x for x in r])
        except OSError as e:
            print('Field log write failed: %s' % e, flush=True)

    def nodes(self):
        return sorted(self.rows)

    def select(self, nid, t0, t1):
        return [r for r in self.rows.get(nid, ()) if t0 <= r[0] <= t1]

    def series(self, nid, t0, t1, max_pts=MAX_RESP):
        """Rows of one node in [t0, t1], reduced to at most max_pts buckets: the mean of each column,
        except flame/cal/via/level (the max: one flame frame in a bucket stays visible)."""
        rows = self.select(nid, t0, t1)
        if len(rows) <= max_pts:
            return rows
        span = max(1, t1 - t0)
        out, cur, key = [], [], None
        for r in rows:
            k = int((r[0] - t0) * max_pts / span)
            if k != key and cur:
                out.append(self._merge(cur))
                cur = []
            key = k
            cur.append(r)
        if cur:
            out.append(self._merge(cur))
        return out

    @staticmethod
    def _merge(rs):
        m = [rs[-1][0], rs[0][1]]
        for i in range(2, len(COLS)):
            vs = [r[i] for r in rs if r[i] is not None]
            if not vs:
                m.append(None)
            elif COLS[i] in ('flame', 'cal', 'via', 'level', 'lost'):
                m.append(max(vs))
            else:
                m.append(round(sum(vs) / len(vs), 2))
        return m

    def csv_text(self, nid, t0, t1):
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['time'] + COLS)
        ids = [nid] if nid else self.nodes()
        rows = sorted((r for n in ids for r in self.select(n, t0, t1)), key=lambda r: r[0])
        for r in rows:
            w.writerow([time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r[0] / 1000))] +
                       ['' if x is None else x for x in r])
        return buf.getvalue()
