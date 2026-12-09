"""Build the extra offline map views and the road graph for Watchtower (Jebel Bargou).

Run after build_map.py, on a computer with internet (or with the caches already filled):

  python tools/build_views.py --dem <dem tile folder> --land <overpass land.json> --ways <overpass ways.json>

Outputs (in watchtower/map/):
  bargou-plan.jpg    light cartographic view: land cover, water, built-up areas, soft relief shading
  bargou-relief.jpg  terrain view: elevation tint, hillshade and contour lines every 20 m
  graph.js           road network as a graph for shortest-route search, plus the projection

Sources:
  Elevation: Terrain Tiles on AWS (Terrarium encoding), Mapzen and contributors; in Tunisia mostly SRTM (NASA).
  Vectors: (c) OpenStreetMap contributors, ODbL.
  Forest cover: derived from the Sentinel-2 cloudless 2016 image (EOX, CC BY 4.0) already in map/bargou.jpg,
  because OpenStreetMap maps very little forest here.

Overpass queries used (bbox 36.000,9.510,36.115,9.710, "out geom"):
  ways:  highway ~ trunk|primary|secondary|tertiary|unclassified|track|residential
  land:  landuse=*, natural ~ wood|scrub|water|bare_rock|heath|grassland, waterway ~ river|stream|canal|drain, building=*
"""
import argparse
import io
import json
import math
import os
import time
import urllib.request

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

SOUTH, WEST, NORTH, EAST = 36.005, 9.515, 36.110, 9.705
ZOOM = 14            # zoom of the satellite mosaic in build_map.py
TILE = 256
OUT_WIDTH = 1800
DEM_ZOOM = 13
DEM_URL = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'
SS = 2               # supersampling for anti-aliased vector drawing

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '..', 'watchtower', 'map')


def world_px(lat, lon, z=ZOOM):
    n = TILE * 2 ** z
    x = (lon + 180) / 360 * n
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


def projection():
    """Same crop and scale as build_map.py, so every view lines up pixel for pixel."""
    x0, y0 = world_px(NORTH, WEST)
    x1, y1 = world_px(SOUTH, EAST)
    tx0, ty0 = int(x0 // TILE), int(y0 // TILE)
    cw = round(x1 - tx0 * TILE) - round(x0 - tx0 * TILE)
    ch = round(y1 - ty0 * TILE) - round(y0 - ty0 * TILE)
    scale = OUT_WIDTH / cw
    W, H = OUT_WIDTH, round(ch * scale)
    # build_map.py crops at rounded pixel positions: use the same origin
    ox = tx0 * TILE + round(x0 - tx0 * TILE)
    oy = ty0 * TILE + round(y0 - ty0 * TILE)
    m_per_px = 156543.03392 * math.cos(math.radians((SOUTH + NORTH) / 2)) / 2 ** ZOOM / scale
    return ox, oy, scale, W, H, m_per_px


def fetch(url, path):
    if not os.path.exists(path):
        req = urllib.request.Request(url, headers={'User-Agent': 'watchtower-map-builder/1.0'})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        with open(path, 'wb') as f:
            f.write(data)
        time.sleep(0.15)
    return path


def elevation(dem_dir, ox, oy, scale, W, H):
    """Elevation in metres on the output pixel grid (bilinear from Terrarium tiles)."""
    f = 2 ** (ZOOM - DEM_ZOOM)
    gx0, gy0 = ox / f, oy / f
    gx1, gy1 = (ox + W / scale) / f, (oy + H / scale) / f
    tx0, ty0, tx1, ty1 = int(gx0 // TILE), int(gy0 // TILE), int(gx1 // TILE), int(gy1 // TILE)
    mos = np.zeros(((ty1 - ty0 + 1) * TILE, (tx1 - tx0 + 1) * TILE))
    for ty in range(ty0, ty1 + 1):
        for tx in range(tx0, tx1 + 1):
            p = fetch(DEM_URL.format(z=DEM_ZOOM, x=tx, y=ty), os.path.join(dem_dir, f'{DEM_ZOOM}_{tx}_{ty}.png'))
            a = np.asarray(Image.open(p).convert('RGB')).astype(np.float64)
            mos[(ty - ty0) * TILE:(ty - ty0 + 1) * TILE, (tx - tx0) * TILE:(tx - tx0 + 1) * TILE] = a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
    xs = (ox + (np.arange(W) + .5) / scale) / f - tx0 * TILE - .5
    ys = (oy + (np.arange(H) + .5) / scale) / f - ty0 * TILE - .5
    X, Y = np.meshgrid(xs, ys)
    xi, yi = np.clip(X.astype(int), 0, mos.shape[1] - 2), np.clip(Y.astype(int), 0, mos.shape[0] - 2)
    fx, fy = X - xi, Y - yi
    return (mos[yi, xi] * (1 - fx) * (1 - fy) + mos[yi, xi + 1] * fx * (1 - fy) +
            mos[yi + 1, xi] * (1 - fx) * fy + mos[yi + 1, xi + 1] * fx * fy)


def hillshade(E, m, az=315, alt=45, z=1.6):
    gy, gx = np.gradient(E * z, m)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    a, b = math.radians(360 - az + 90), math.radians(alt)
    hs = np.sin(b) * np.cos(slope) + np.cos(b) * np.sin(slope) * np.cos(a - aspect)
    return np.clip(hs, 0, 1)


def blend(base, color, mask):
    """base, color: HxWx3 floats; mask: HxW 0..1"""
    m = mask[..., None]
    return base * (1 - m) + np.asarray(color, dtype=np.float64) * m


def poly_mask(polys, W, H, blur=0):
    img = Image.new('L', (W * SS, H * SS), 0)
    d = ImageDraw.Draw(img)
    for p in polys:
        if len(p) >= 3:
            d.polygon([(x * SS, y * SS) for x, y in p], fill=255)
    img = img.resize((W, H), Image.LANCZOS)
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    return np.asarray(img).astype(np.float64) / 255


def line_layer(lines, W, H, width):
    img = Image.new('L', (W * SS, H * SS), 0)
    d = ImageDraw.Draw(img)
    for p in lines:
        if len(p) >= 2:
            d.line([(x * SS, y * SS) for x, y in p], fill=255, width=max(1, round(width * SS)), joint='curve')
    return np.asarray(img.resize((W, H), Image.LANCZOS)).astype(np.float64) / 255


def rdp(pts, eps):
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
    ap.add_argument('--dem', required=True)
    ap.add_argument('--land', required=True)
    ap.add_argument('--ways', required=True)
    args = ap.parse_args()
    os.makedirs(args.dem, exist_ok=True)
    ox, oy, scale, W, H, mpp = projection()

    def to_map(lat, lon):
        x, y = world_px(lat, lon)
        return ((x - ox) * scale, (y - oy) * scale)

    sat_img = Image.open(os.path.join(OUT, 'bargou.jpg')).convert('RGB')
    assert sat_img.size == (W, H), (sat_img.size, (W, H))
    E = elevation(args.dem, ox, oy, scale, W, H)
    hs = hillshade(E, mpp)

    # vegetation from the satellite image: greener and darker than the dry fields around
    sat = np.asarray(sat_img.filter(ImageFilter.GaussianBlur(2))).astype(np.float64)
    R, G, B = sat[..., 0], sat[..., 1], sat[..., 2]
    bright = (R + G + B) / 3
    greenness = (G - R) + 0.5 * (G - B)
    veg = np.clip((greenness + 4) / 14, 0, 1) * np.clip((150 - bright) / 60, 0, 1)
    veg = np.asarray(Image.fromarray((veg * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(3))).astype(np.float64) / 255
    veg = np.clip((veg - 0.18) / 0.3, 0, 1)

    land = json.load(open(args.land, encoding='utf-8'))['elements']
    groups = {'farm': [], 'orchard': [], 'built': [], 'buildings': [], 'wood': [], 'scrub': [], 'water': [], 'streams': [], 'grass': []}
    for e in land:
        t = e.get('tags', {})
        geoms = []
        if e['type'] == 'way' and e.get('geometry'):
            geoms = [e['geometry']]
        elif e['type'] == 'relation':
            geoms = [m['geometry'] for m in e.get('members', []) if m.get('role') == 'outer' and m.get('geometry')]
        for g in geoms:
            p = [to_map(q['lat'], q['lon']) for q in g if q]
            lu, nat, ww = t.get('landuse'), t.get('natural'), t.get('waterway')
            if ww:
                groups['streams'].append(p)
            elif 'building' in t:
                groups['buildings'].append(p)
            elif nat == 'water' or lu == 'reservoir':
                groups['water'].append(p)
            elif lu == 'forest' or nat == 'wood':
                groups['wood'].append(p)
            elif nat in ('scrub', 'heath'):
                groups['scrub'].append(p)
            elif lu in ('orchard', 'vineyard'):
                groups['orchard'].append(p)
            elif lu in ('residential', 'farmyard', 'industrial', 'commercial', 'cemetery'):
                groups['built'].append(p)
            elif lu in ('meadow', 'grass') or nat == 'grassland':
                groups['grass'].append(p)
            elif lu == 'farmland':
                groups['farm'].append(p)

    # ---------- plan view (light, like a road map) ----------
    plan = np.ones((H, W, 3)) * np.array([241, 239, 231], dtype=np.float64)
    plan = blend(plan, (236, 238, 220), poly_mask(groups['farm'], W, H))
    plan = blend(plan, (226, 236, 210), poly_mask(groups['grass'], W, H))
    plan = blend(plan, (220, 233, 200), poly_mask(groups['orchard'], W, H))
    plan = blend(plan, (205, 226, 189), np.maximum(veg * 0.85, poly_mask(groups['scrub'], W, H) * 0.7))
    plan = blend(plan, (186, 216, 168), np.maximum(np.clip((veg - 0.55) / 0.45, 0, 1), poly_mask(groups['wood'], W, H)))
    plan = blend(plan, (232, 227, 219), poly_mask(groups['built'], W, H))
    plan = blend(plan, (214, 207, 196), poly_mask(groups['buildings'], W, H))
    plan = blend(plan, (170, 211, 223), poly_mask(groups['water'], W, H))
    plan = blend(plan, (156, 201, 230), line_layer(groups['streams'], W, H, 1.4))
    plan = plan * (0.84 + 0.2 * hs[..., None])          # soft relief, as on a road map
    Image.fromarray(np.clip(plan, 0, 255).astype(np.uint8)).save(os.path.join(OUT, 'bargou-plan.jpg'), quality=80, optimize=True, progressive=True)

    # ---------- relief view (terrain) ----------
    lo, hi = np.percentile(E, 1), np.percentile(E, 99.8)
    tnorm = np.clip((E - lo) / (hi - lo), 0, 1)
    stops = [(0.0, (222, 232, 205)), (0.35, (206, 222, 184)), (0.6, (214, 206, 168)), (0.82, (196, 176, 142)), (1.0, (236, 230, 222))]
    tint = np.zeros((H, W, 3))
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        m = (tnorm >= a) & (tnorm <= b)
        f = ((tnorm - a) / (b - a))[..., None]
        tint[m] = (np.array(ca) * (1 - f) + np.array(cb) * f)[m]
    relief = tint * (0.5 + 0.6 * hs[..., None])
    relief = blend(relief, (180, 205, 160), veg * 0.35)
    relief = blend(relief, (156, 201, 230), line_layer(groups['streams'], W, H, 1.2))
    relief = blend(relief, (170, 211, 223), poly_mask(groups['water'], W, H))
    # contours: 20 m thin, 100 m stronger
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    Es = E.copy()
    for _ in range(3):  # light smoothing so contours do not zigzag on the upsampled DEM
        Es = (Es + np.roll(Es, 1, 0) + np.roll(Es, -1, 0) + np.roll(Es, 1, 1) + np.roll(Es, -1, 1)) / 5
    levels = np.arange(math.floor(E.min() / 20) * 20, E.max() + 20, 20)
    cs = plt.contour(np.arange(W), np.arange(H), Es, levels=levels)
    thin, thick = [], []
    for lev, segs in zip(cs.levels, cs.allsegs):
        for s in segs:
            if len(s) > 4:
                (thick if lev % 100 == 0 else thin).append([(float(x), float(y)) for x, y in s])
    plt.close('all')
    relief = blend(relief, (120, 100, 72), line_layer(thin, W, H, 0.7) * 0.35)
    relief = blend(relief, (110, 88, 60), line_layer(thick, W, H, 1.3) * 0.65)
    Image.fromarray(np.clip(relief, 0, 255).astype(np.uint8)).save(os.path.join(OUT, 'bargou-relief.jpg'), quality=80, optimize=True, progressive=True)

    # ---------- road graph ----------
    # Junctions (nodes shared by several ways, and way ends) become graph vertices; the road between two
    # junctions becomes one edge with its simplified shape and length in metres.
    ways = json.load(open(args.ways, encoding='utf-8'))['elements']
    CLS = {'trunk': 1, 'primary': 1, 'secondary': 2, 'tertiary': 3, 'unclassified': 4, 'residential': 6, 'track': 5}
    kept, uses = [], {}
    for w in ways:
        t = w.get('tags', {})
        c = CLS.get(t.get('highway'))
        if not c or not w.get('geometry') or len(w['nodes']) != len(w['geometry']):
            continue
        kept.append((w, c))
        for i, nid in enumerate(w['nodes']):
            uses[nid] = uses.get(nid, 0) + (2 if i in (0, len(w['nodes']) - 1) else 1)
    vindex, verts, edges, geoms, names, name_ix, res_lines = {}, [], [], [], [], {}, []

    def vert(nid, g):
        if nid not in vindex:
            x, y = to_map(g['lat'], g['lon'])
            vindex[nid] = len(verts)
            verts.append((round(x, 1), round(y, 1)))
        return vindex[nid]

    for w, c in kept:
        t = w['tags']
        key = (t.get('name:fr') or t.get('name') or '', t.get('name:ar') or '', t.get('ref') or '')
        if key not in name_ix:
            name_ix[key] = len(names)
            names.append(list(key))
        ni = name_ix[key]
        pts = [to_map(g['lat'], g['lon']) for g in w['geometry']]
        start = 0
        for i in range(1, len(pts)):
            if uses[w['nodes'][i]] > 1 or i == len(pts) - 1:
                seg = pts[start:i + 1]
                length = sum(math.hypot(seg[j + 1][0] - seg[j][0], seg[j + 1][1] - seg[j][1]) for j in range(len(seg) - 1)) * mpp
                a = vert(w['nodes'][start], w['geometry'][start])
                b = vert(w['nodes'][i], w['geometry'][i])
                if a != b or length > 1:
                    shape = rdp(seg, 0.6)
                    geoms.append([round(v, 1) for p in shape for v in p])
                    edges.append((a, b, c, ni, round(length)))
                start = i
        if c == 6:
            res_lines.append([round(v, 1) for p in rdp(pts, 0.8) for v in p])
    graph = {
        'proj': {'ox': ox, 'oy': oy, 'scale': scale, 'zoom': ZOOM},
        'kmh': {'1': 70, '2': 60, '3': 50, '4': 40, '5': 15, '6': 25},
        'v': [v for p in verts for v in p],
        'e': [v for e in edges for v in e],      # a, b, class, name index, length (m); shape in g[i]
        'g': geoms,
        'names': names,
        'res': res_lines,
    }
    with open(os.path.join(OUT, 'graph.js'), 'w', encoding='utf-8') as f:
        f.write('/* Generated by tools/build_views.py. Do not edit. Road graph in map pixels (OpenStreetMap, ODbL). */\nwindow.ROADGRAPH = ')
        json.dump(graph, f, ensure_ascii=False, separators=(',', ':'))
        f.write(';\n')
    print(json.dumps({'verts': len(verts), 'edges': len(edges), 'names': len(names), 'elev': [float(E.min()), float(E.max())],
                      'veg_share': float((veg > .5).mean()), 'contours': [len(thin), len(thick)]}))


if __name__ == '__main__':
    main()
