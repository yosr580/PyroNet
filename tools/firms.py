"""Fetch NASA FIRMS active-fire detections for the Watchtower map area.

Writes watchtower/data/firms.json, which the dashboard reads (demo mode) and which documents the
format the central node sends as `state.hotspots` (live mode). Positions are given in lat/lon and in
pixels of the base map, with the same Web Mercator projection as map/graph.js.

FIRMS is NASA's Fire Information for Resource Management System. Free key (MAP_KEY) by email:
https://firms.modaps.eosdis.nasa.gov/api/map_key/  - limit 5000 transactions per 10 minutes.
Area API: /api/area/csv/[MAP_KEY]/[SOURCE]/[west,south,east,north]/[DAY_RANGE 1..5]

Satellite detections arrive hours after the pass and a pixel is 375 m (VIIRS) or 1 km (MODIS):
they confirm and widen coverage, they do not replace the ground sensors.

Usage:
  set FIRMS_MAP_KEY=your_key          (PowerShell: $env:FIRMS_MAP_KEY="your_key")
  python tools/firms.py               once
  python tools/firms.py --every 600   every 10 minutes, until stopped
  python tools/firms.py --csv file.csv --bbox w,s,e,n    parse a downloaded FIRMS CSV (testing)
"""
import argparse, csv, io, json, math, os, re, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, 'watchtower')
API = 'https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{src}/{bbox}/{days}'
SOURCES = ['VIIRS_SNPP_NRT', 'VIIRS_NOAA20_NRT', 'VIIRS_NOAA21_NRT', 'MODIS_NRT']
SAT_NAME = {'N': 'Suomi NPP', 'N20': 'NOAA-20', 'N21': 'NOAA-21', 'A': 'Aqua', 'T': 'Terra'}
UA = 'watchtower-firms/1.0'


def load_js_object(path, var):
    """Read the JSON object assigned to window.<var> in a generated map file."""
    txt = open(path, encoding='utf-8').read()
    i = txt.index('window.' + var + ' =') + len('window.' + var + ' =')
    return json.JSONDecoder().raw_decode(txt[i:].lstrip())[0]


class Projection:
    """Same maths as route.js fromLatLon: Web Mercator world pixels at `zoom`, shifted and scaled."""
    def __init__(self):
        g = load_js_object(os.path.join(WEB, 'map', 'graph.js'), 'ROADGRAPH')['proj']
        b = load_js_object(os.path.join(WEB, 'map', 'bargou.js'), 'BASEMAP')
        self.ox, self.oy, self.scale, self.zoom = g['ox'], g['oy'], g['scale'], g['zoom']
        self.w, self.h, self.mpp = b['w'], b['h'], b['m_per_px']
        self.n = 256 * 2 ** self.zoom

    def to_px(self, lat, lon):
        s = math.sin(math.radians(lat))
        x = (lon + 180) / 360 * self.n
        y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * self.n
        return (x - self.ox) * self.scale, (y - self.oy) * self.scale

    def to_latlon(self, px, py):
        x, y = px / self.scale + self.ox, py / self.scale + self.oy
        lon = x / self.n * 360 - 180
        lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / self.n))))
        return lat, lon

    def bbox(self, pad_km):
        """west,south,east,north of the map image, widened by pad_km (fires just outside still matter)."""
        s, w = self.to_latlon(0, self.h)
        n, e = self.to_latlon(self.w, 0)
        dlat = pad_km / 111.32
        dlon = pad_km / (111.32 * math.cos(math.radians((n + s) / 2)))
        return [round(w - dlon, 4), round(s - dlat, 4), round(e + dlon, 4), round(n + dlat, 4)]


def confidence(sensor, raw):
    """VIIRS gives low/nominal/high; MODIS gives 0-100 (FIRMS classes: <30 low, 30-79 nominal, >=80 high)."""
    raw = (raw or '').strip().lower()
    if raw in ('l', 'low'): return 'low'
    if raw in ('n', 'nominal'): return 'nominal'
    if raw in ('h', 'high'): return 'high'
    try:
        v = float(raw)
    except ValueError:
        return 'low'
    return 'high' if v >= 80 else 'nominal' if v >= 30 else 'low'


def parse(text, proj, bbox, source=''):
    rows = list(csv.DictReader(io.StringIO(text)))
    if rows and 'latitude' not in rows[0]:
        raise ValueError('unexpected answer from FIRMS: ' + text[:120].strip())
    out = []
    w, s, e, n = bbox
    for r in rows:
        try:
            lat, lon = float(r['latitude']), float(r['longitude'])
        except (KeyError, ValueError):
            continue
        if not (s <= lat <= n and w <= lon <= e):
            continue
        sensor = 'MODIS' if 'brightness' in r else 'VIIRS'
        t = (r.get('acq_time') or '0').zfill(4)
        when = datetime.strptime(r['acq_date'] + t, '%Y-%m-%d%H%M').replace(tzinfo=timezone.utc)
        x, y = proj.to_px(lat, lon)
        sat = (r.get('satellite') or '').strip()
        out.append({
            'id': '%s-%s%s-%.4f,%.4f' % (sat or sensor, r['acq_date'], t, lat, lon),
            'lat': lat, 'lon': lon, 'x': round(x, 1), 'y': round(y, 1),
            'ts': int(when.timestamp() * 1000),
            'sensor': sensor, 'sat': SAT_NAME.get(sat, sat), 'source': source,
            'conf': confidence(sensor, r.get('confidence')), 'conf_raw': r.get('confidence'),
            'frp': float(r['frp']) if r.get('frp') else None,           # fire radiative power, MW
            'scan': float(r['scan']) if r.get('scan') else None,        # pixel size across track, km
            'track': float(r['track']) if r.get('track') else None,     # pixel size along track, km
            'dn': r.get('daynight'),
            'bright': float(r.get('bright_ti4') or r.get('brightness') or 0) or None,  # K
        })
    return out


def fetch(key, src, bbox, days):
    url = API.format(key=key, src=src, bbox=','.join(str(v) for v in bbox), days=days)
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:  # FIRMS explains the problem in the body ("Invalid MAP_KEY.")
        body = e.read().decode('utf-8', 'replace').strip()[:120]
        raise ValueError('HTTP %d %s' % (e.code, body or e.reason))


def write(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)   # the dashboard never reads a half-written file


def run_once(args, proj):
    bbox = [float(v) for v in args.bbox.split(',')] if args.bbox else proj.bbox(args.pad)
    doc = {'source': 'NASA FIRMS', 'updated': int(time.time() * 1000), 'bbox': bbox, 'days': args.days,
           'sources': [], 'status': 'ok', 'error': None, 'hotspots': []}
    seen = set()
    if args.csv:
        doc['sources'] = ['file:' + os.path.basename(args.csv)]
        doc['hotspots'] = parse(open(args.csv, encoding='utf-8').read(), proj, bbox, 'file')
    else:
        errors = []
        for src in args.sources.split(','):
            try:
                text = fetch(args.key, src, bbox, args.days)
                if re.match(r'\s*invalid', text, re.I):
                    raise ValueError(text.strip()[:120])
                for h in parse(text, proj, bbox, src):
                    if h['id'] not in seen:
                        seen.add(h['id']); doc['hotspots'].append(h)
                doc['sources'].append(src)
            except (urllib.error.URLError, ValueError, OSError) as e:
                errors.append('%s: %s' % (src, e))
        if errors:
            doc['error'] = '; '.join(errors)
            if not doc['sources']:
                doc['status'] = 'error'
    doc['hotspots'].sort(key=lambda h: h['ts'], reverse=True)
    if doc['hotspots']:
        doc['last_pass'] = doc['hotspots'][0]['ts']
    write(args.out, doc)
    on_map = sum(1 for h in doc['hotspots'] if 0 <= h['x'] <= proj.w and 0 <= h['y'] <= proj.h)
    print('%s  %s  %d detections (%d on the map)  bbox %s%s' % (
        datetime.now().strftime('%H:%M:%S'), doc['status'], len(doc['hotspots']), on_map,
        ','.join(str(v) for v in bbox), ('  errors: ' + doc['error']) if doc['error'] else ''))
    return doc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--key', default=os.environ.get('FIRMS_MAP_KEY'), help='FIRMS MAP_KEY (default: env FIRMS_MAP_KEY)')
    ap.add_argument('--sources', default=','.join(SOURCES))
    ap.add_argument('--days', type=int, default=1, choices=[1, 2, 3, 4, 5], help='days back, 1 = today (UTC)')
    ap.add_argument('--pad', type=float, default=5, help='km added around the map area')
    ap.add_argument('--bbox', help='override the area: west,south,east,north')
    ap.add_argument('--out', default=os.path.join(WEB, 'data', 'firms.json'))
    ap.add_argument('--every', type=int, default=0, help='repeat every N seconds (min 300)')
    ap.add_argument('--csv', help='parse a local FIRMS CSV instead of calling the API')
    args = ap.parse_args()
    if not args.key and not args.csv:
        sys.exit('No FIRMS key. Get one free at https://firms.modaps.eosdis.nasa.gov/api/map_key/ '
                 'then set FIRMS_MAP_KEY or pass --key.')
    proj = Projection()
    if not args.every:
        doc = run_once(args, proj)
        sys.exit(1 if doc['status'] == 'error' else 0)
    every = max(300, args.every)  # 4 sources per run; FIRMS data changes a few times a day
    while True:
        try:
            run_once(args, proj)
        except Exception as e:  # keep running through network outages
            print('error:', e)
        time.sleep(every)


if __name__ == '__main__':
    main()
