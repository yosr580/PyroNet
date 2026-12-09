"""Build the offline Watchtower base map for Jebel Bargou (Siliana, Tunisia).

Run once on a computer with internet; the output is copied to the central node's flash.

  python tools/build_map.py --cache <dir> --osm <overpass.json>

Outputs (in watchtower/map/):
  bargou.jpg  satellite image, cropped to the area, Web Mercator
  bargou.js   map metadata + roads, forest and places in image pixel coordinates

Imagery: Sentinel-2 cloudless 2016 by EOX IT Services GmbH (contains modified Copernicus
Sentinel data 2016), licence CC BY 4.0. Only the 2016 layer is CC BY; later years are
CC BY-NC-SA, so do not switch layers without checking the licence.
Vectors: (c) OpenStreetMap contributors, ODbL.
"""
import argparse
import io
import json
import math
import os
import time
import urllib.request

from PIL import Image

# Area: Djebel Bargou ridge with Bargou, Ain Zekkar, Ain Boussaadia and Ksar Lemsa around it.
SOUTH, WEST, NORTH, EAST = 36.005, 9.515, 36.110, 9.705
ZOOM = 14
TILE = 256
TILE_URL = 'https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless_3857/default/g/{z}/{y}/{x}.jpg'
OUT_WIDTH = 1800  # pixels; keeps the JPEG small enough for LittleFS

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '..', 'watchtower', 'map')


def world_px(lat, lon, z=ZOOM):
    """Lat/lon to global Web Mercator pixel coordinates at zoom z."""
    n = TILE * 2 ** z
    x = (lon + 180) / 360 * n
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


def fetch_tile(x, y, cache):
    path = os.path.join(cache, f'{ZOOM}_{x}_{y}.jpg')
    if not os.path.exists(path):
        req = urllib.request.Request(TILE_URL.format(z=ZOOM, x=x, y=y), headers={'User-Agent': 'watchtower-map-builder/1.0'})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        with open(path, 'wb') as f:
            f.write(data)
        time.sleep(0.15)
    return Image.open(path).convert('RGB')


def rdp(pts, eps):
    """Ramer-Douglas-Peucker line simplification."""
    if len(pts) < 3:
        return pts
    (x1, y1), (x2, y2) = pts[0], pts[-1]
    dx, dy = x2 - x1, y2 - y1
    norm = math.hypot(dx, dy) or 1e-9
    best, idx = 0, 0
    for i in range(1, len(pts) - 1):
        d = abs(dy * pts[i][0] - dx * pts[i][1] + x2 * y1 - y2 * x1) / norm
        if d > best:
            best, idx = d, i
    if best <= eps:
        return [pts[0], pts[-1]]
    return rdp(pts[:idx + 1], eps)[:-1] + rdp(pts[idx:], eps)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache', required=True, help='folder for downloaded tiles')
    ap.add_argument('--osm', required=True, help='Overpass JSON with highways and forest (out geom)')
    args = ap.parse_args()
    os.makedirs(args.cache, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)

    x0, y0 = world_px(NORTH, WEST)
    x1, y1 = world_px(SOUTH, EAST)
    tx0, ty0, tx1, ty1 = int(x0 // TILE), int(y0 // TILE), int(x1 // TILE), int(y1 // TILE)
    mosaic = Image.new('RGB', ((tx1 - tx0 + 1) * TILE, (ty1 - ty0 + 1) * TILE))
    for ty in range(ty0, ty1 + 1):
        for tx in range(tx0, tx1 + 1):
            mosaic.paste(fetch_tile(tx, ty, args.cache), ((tx - tx0) * TILE, (ty - ty0) * TILE))
    crop = mosaic.crop((round(x0 - tx0 * TILE), round(y0 - ty0 * TILE), round(x1 - tx0 * TILE), round(y1 - ty0 * TILE)))
    scale = OUT_WIDTH / crop.width
    img = crop.resize((OUT_WIDTH, round(crop.height * scale)), Image.LANCZOS)
    img.save(os.path.join(OUT, 'bargou.jpg'), quality=72, optimize=True, progressive=True)
    W, H = img.size

    def to_map(lat, lon):
        x, y = world_px(lat, lon)
        return [round((x - x0) * scale, 1), round((y - y0) * scale, 1)]

    # metres per map pixel at the centre latitude
    mid = (SOUTH + NORTH) / 2
    m_per_px = 156543.03392 * math.cos(math.radians(mid)) / 2 ** ZOOM / scale

    osm = json.load(open(args.osm, encoding='utf-8'))
    keep = {'trunk': 1, 'primary': 1, 'secondary': 2, 'tertiary': 3, 'unclassified': 4, 'track': 5}
    roads, forest = [], []
    for e in osm['elements']:
        t = e.get('tags', {})
        geom = e.get('geometry')
        if not geom:
            continue
        pts = [to_map(g['lat'], g['lon']) for g in geom]
        if t.get('highway') in keep:
            pts = rdp(pts, 1.2)
            if len(pts) >= 2:
                roads.append({'c': keep[t['highway']], 'ref': t.get('ref', ''), 'p': pts})
        elif t.get('landuse') == 'forest' or t.get('natural') in ('wood', 'scrub'):
            pts = rdp(pts, 2.0)
            if len(pts) >= 4:
                forest.append({'k': t.get('natural') or 'forest', 'p': pts})

    meta = {
        'image': 'map/bargou.jpg', 'w': W, 'h': H, 'm_per_px': round(m_per_px, 3),
        'bbox': [SOUTH, WEST, NORTH, EAST], 'zoom': ZOOM,
        'attribution': 'Imagery: Sentinel-2 cloudless 2016, EOX (CC BY 4.0) · Map data: © OpenStreetMap contributors',
        'roads': roads, 'forest': forest,
    }
    with open(os.path.join(OUT, 'bargou.js'), 'w', encoding='utf-8') as f:
        f.write('/* Generated by tools/build_map.py. Do not edit. */\nwindow.BASEMAP = ')
        json.dump(meta, f, ensure_ascii=False, separators=(',', ':'))
        f.write(';\n')
    # projection helper parameters, for placing nodes and fires by lat/lon
    print(json.dumps({'w': W, 'h': H, 'm_per_px': m_per_px, 'x0': x0, 'y0': y0, 'scale': scale,
                      'roads': len(roads), 'forest': len(forest)}))


if __name__ == '__main__':
    main()
