/* Shortest route on the offline road graph (map/graph.js, from OpenStreetMap).
   Cost is driving time: each road class has a speed. Roads that cross a forecast fire front
   cost four times more, so the route goes around a fire's head when another road exists.
   The last stretch from the road to the fire is on foot, at 4 km/h. Everything is in map pixels. */
(function () {
  'use strict';
  var G = window.ROADGRAPH, BM = window.BASEMAP;
  if (!G || !BM) { window.Router = null; return; }
  var MPP = BM.m_per_px, FOOT_KMH = 4, DANGER = 4;
  var V = G.v, E = G.e, NE = E.length / 5, NV = V.length / 2;

  // adjacency: for each vertex, list of edge indexes
  var adj = [];
  for (var i = 0; i < NV; i++) adj.push([]);
  for (var k = 0; k < NE; k++) { adj[E[k * 5]].push(k); adj[E[k * 5 + 1]].push(k); }
  // cumulative pixel length along each edge shape, to split an edge where a point projects onto it
  var cum = G.g.map(function (s) {
    var c = [0];
    for (var j = 2; j < s.length; j += 2) c.push(c[c.length - 1] + Math.hypot(s[j] - s[j - 2], s[j + 1] - s[j - 1]));
    return c;
  });

  function minutesPerMetre(cls) { return 60 / (G.kmh[cls] * 1000); }

  function inEllipse(x, y, e, grow) {
    var r = -e.rot * Math.PI / 180, dx = x - e.cx, dy = y - e.cy;
    var u = dx * Math.cos(r) - dy * Math.sin(r), v = dx * Math.sin(r) + dy * Math.cos(r);
    var rx = e.rx * (1 + e.unc * grow), ry = e.ry * (1 + e.unc * grow);
    return (u * u) / (rx * rx) + (v * v) / (ry * ry) <= 1;
  }
  function edgeFactor(k, fronts) {
    if (!fronts.length) return 1;
    var s = G.g[k];
    for (var j = 0; j < s.length; j += 2) for (var f = 0; f < fronts.length; f++) if (inEllipse(s[j], s[j + 1], fronts[f], 1)) return DANGER;
    return 1;
  }

  /* nearest point on any road: edge, segment, position and distance (px) */
  function snap(x, y) {
    var best = { d: 1e18 };
    for (var k = 0; k < NE; k++) {
      var s = G.g[k];
      for (var j = 0; j + 3 < s.length; j += 2) {
        var ax = s[j], ay = s[j + 1], dx = s[j + 2] - ax, dy = s[j + 3] - ay, L = dx * dx + dy * dy || 1e-9;
        var t = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / L));
        var px = ax + t * dx, py = ay + t * dy, d = (px - x) * (px - x) + (py - y) * (py - y);
        if (d < best.d) best = { d: d, k: k, seg: j / 2, t: t, x: px, y: py };
      }
    }
    var c = cum[best.k], total = c[c.length - 1] || 1e-9;
    var along = c[best.seg] + best.t * (c[best.seg + 1] - c[best.seg]);
    best.fa = along / total;                       // fraction of the edge from vertex a
    best.dist = Math.sqrt(best.d) * MPP;           // metres off road
    return best;
  }

  /* shape points of edge k between two fractions (0 = vertex a, 1 = vertex b), in travel order */
  function partial(k, from, to) {
    var s = G.g[k], c = cum[k], total = c[c.length - 1] || 1e-9, out = [];
    function at(f) {
      var d = f * total, j = 0;
      while (j < c.length - 2 && c[j + 1] < d) j++;
      var seg = c[j + 1] - c[j] || 1e-9, t = (d - c[j]) / seg;
      return [s[j * 2] + t * (s[j * 2 + 2] - s[j * 2]), s[j * 2 + 1] + t * (s[j * 2 + 3] - s[j * 2 + 1])];
    }
    out.push(at(from));
    var n = c.length;
    if (from < to) { for (var i = 0; i < n; i++) if (c[i] / total > from && c[i] / total < to) out.push([s[i * 2], s[i * 2 + 1]]); }
    else { for (var r = n - 1; r >= 0; r--) if (c[r] / total < from && c[r] / total > to) out.push([s[r * 2], s[r * 2 + 1]]); }
    out.push(at(to));
    return out;
  }

  /* binary heap on [cost, vertex] */
  function Heap() { this.a = []; }
  Heap.prototype.push = function (c, v) {
    var a = this.a, i = a.length; a.push([c, v]);
    while (i > 0) { var p = (i - 1) >> 1; if (a[p][0] <= a[i][0]) break; var t = a[p]; a[p] = a[i]; a[i] = t; i = p; }
  };
  Heap.prototype.pop = function () {
    var a = this.a, top = a[0], last = a.pop();
    if (a.length) {
      a[0] = last; var i = 0;
      for (;;) {
        var l = i * 2 + 1, r = l + 1, m = i;
        if (l < a.length && a[l][0] < a[m][0]) m = l;
        if (r < a.length && a[r][0] < a[m][0]) m = r;
        if (m === i) break; var t = a[m]; a[m] = a[i]; a[i] = t; i = m;
      }
    }
    return top;
  };

  /* from, to: {x, y} in map pixels. fronts: spread ellipses to avoid. */
  function route(from, to, fronts) {
    fronts = fronts || [];
    var S = snap(from.x, from.y), T = snap(to.x, to.y);
    var fac = new Float64Array(NE); for (var k = 0; k < NE; k++) fac[k] = edgeFactor(k, fronts);
    function cost(k, frac) { return E[k * 5 + 4] * frac * minutesPerMetre(E[k * 5 + 2]) * fac[k]; }
    var dist = new Float64Array(NV).fill(Infinity), prev = new Int32Array(NV).fill(-1), done = new Uint8Array(NV);
    var h = new Heap(), a0 = E[S.k * 5], b0 = E[S.k * 5 + 1];
    dist[a0] = cost(S.k, S.fa); prev[a0] = -2; h.push(dist[a0], a0);
    if (cost(S.k, 1 - S.fa) < dist[b0]) { dist[b0] = cost(S.k, 1 - S.fa); prev[b0] = -3; h.push(dist[b0], b0); }
    while (h.a.length) {
      var top = h.pop(), u = top[1];
      if (done[u]) continue; done[u] = 1;
      var list = adj[u];
      for (var q = 0; q < list.length; q++) {
        var e = list[q], v = E[e * 5] === u ? E[e * 5 + 1] : E[e * 5];
        var nd = dist[u] + cost(e, 1);
        if (nd < dist[v]) { dist[v] = nd; prev[v] = e; h.push(nd, v); }
      }
    }
    var ta = E[T.k * 5], tb = E[T.k * 5 + 1];
    var viaA = dist[ta] + cost(T.k, T.fa), viaB = dist[tb] + cost(T.k, 1 - T.fa);
    var same = S.k === T.k ? cost(S.k, Math.abs(S.fa - T.fa)) : Infinity;
    if (!isFinite(Math.min(viaA, viaB, same))) return null;

    // rebuild the path as shape points and as a list of [edge, metres] for directions
    var pts = [[from.x, from.y]], legs = [];
    function addPts(list) { list.forEach(function (p) { pts.push(p); }); }
    if (same <= Math.min(viaA, viaB)) {
      addPts(partial(S.k, S.fa, T.fa)); legs.push([S.k, E[S.k * 5 + 4] * Math.abs(S.fa - T.fa)]);
    } else {
      var end = viaA <= viaB ? ta : tb, chain = [], v2 = end;
      while (prev[v2] >= 0) { var e2 = prev[v2]; chain.unshift([e2, v2]); v2 = E[e2 * 5] === v2 ? E[e2 * 5 + 1] : E[e2 * 5]; }
      // first piece: from the snapped start to the first vertex
      var firstIsA = prev[v2] === -2;
      addPts(partial(S.k, S.fa, firstIsA ? 0 : 1)); legs.push([S.k, E[S.k * 5 + 4] * (firstIsA ? S.fa : 1 - S.fa)]);
      chain.forEach(function (c) {
        var e3 = c[0], toB = E[e3 * 5 + 1] === c[1];
        addPts(partial(e3, toB ? 0 : 1, toB ? 1 : 0)); legs.push([e3, E[e3 * 5 + 4]]);
      });
      addPts(partial(T.k, end === ta ? 0 : 1, T.fa)); legs.push([T.k, E[T.k * 5 + 4] * (end === ta ? T.fa : 1 - T.fa)]);
    }
    pts.push([to.x, to.y]);

    // directions: merge consecutive edges with the same road label
    var steps = [], drive = 0, driveMin = 0, crossesFront = false;
    if (S.dist > 80) steps.push({ kind: 'start', m: S.dist });
    legs.forEach(function (l) {
      var k2 = l[0], m = l[1], cls = E[k2 * 5 + 2], nm = G.names[E[k2 * 5 + 3]];
      drive += m; driveMin += m * minutesPerMetre(cls);
      if (fac[k2] > 1) crossesFront = true;
      var key = (nm[2] || nm[0] || '') + '|' + (nm[2] || nm[0] ? '' : cls);
      var last = steps[steps.length - 1];
      if (last && last.kind === 'road' && last.key === key) last.m += m;
      else if (m > 1) steps.push({ kind: 'road', key: key, cls: cls, name: nm, m: m });
    });
    // very short stretches (a junction, a bridge) are not worth a line: fold them into the next road
    var kept = [];
    steps.forEach(function (s, i) {
      var road = steps.filter(function (x) { return x.kind === 'road'; });
      if (s.kind === 'road' && s.m < 200 && road.length > 1) {
        var nx = steps.slice(i + 1).filter(function (x) { return x.kind === 'road'; })[0] || kept.filter(function (x) { return x.kind === 'road'; }).pop();
        if (nx) { nx.m += s.m; return; }
      }
      var last = kept[kept.length - 1];
      if (last && last.kind === 'road' && s.kind === 'road' && last.key === s.key) { last.m += s.m; return; }
      kept.push(s);
    });
    steps = kept;
    var foot = T.dist + (S.dist > 80 ? S.dist : 0);
    steps.push({ kind: 'walk', m: T.dist });
    return {
      pts: pts, roadStart: [S.x, S.y], roadEnd: [T.x, T.y],
      driveM: drive, driveMin: driveMin, footM: foot, footMin: foot / (FOOT_KMH * 1000 / 60),
      steps: steps, crossesFront: crossesFront
    };
  }

  /* lat/lon (GPS) to map pixels, same Web Mercator projection as the base map */
  function fromLatLon(lat, lon) {
    var P = G.proj, n = 256 * Math.pow(2, P.zoom), s = Math.sin(lat * Math.PI / 180);
    var x = (lon + 180) / 360 * n, y = (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * n;
    return { x: (x - P.ox) * P.scale, y: (y - P.oy) * P.scale };
  }

  window.Router = { route: route, snap: snap, fromLatLon: fromLatLon };
})();
