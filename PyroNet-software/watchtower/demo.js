/* Simulated backend for Watchtower.
   It stands in for the central node until the event format is agreed with the electronics team.
   It follows the same contract as the real backend (see README.md): it owns the state, applies the
   alert rules, and receives the same actions (confirm, reject, rank, approve).
   Map units: 1 unit = 10 m. The map is 10 km x 6.4 km.
   Values for the three fires are demo values shaped after the worked example (A and C first, then B). */
(function () {
  'use strict';

  var ESCALATE_AFTER_S = 90;     // operator timer before automatic escalation
  var HIGH_CONFIDENCE = 80;      // fusion score needed for automatic escalation
  var UPDATE_EVERY_S = 20;       // confirmed-fire update period
  var SILENT_AFTER_S = 15 * 60;  // a node is silent after 15 min without contact

  var S, timers = [], onChange, seq = 1, failOnce = {};

  function now() { return Date.now(); }
  function changed() { if (onChange) onChange(); }

  /* Fusion score from the brief: S = 0.6 x node score + 25 x min(FWI/38, 1) + 15 if corroborated, cap 100. */
  function fusion(nodeScore, fwi, corroborated) {
    var s = 0.6 * nodeScore + 25 * Math.min(fwi / 38, 1) + (corroborated ? 15 : 0);
    return Math.min(100, Math.round(s * 10) / 10);
  }

  /* GSM-7 basic set; anything else forces UCS-2 (70 chars per single SMS). */
  var GSM = '@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !"#¤%&\'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà';
  var GSM_EXT = '^{}\\[~]|€';
  function smsInfo(text) {
    var gsm = true, len = 0;
    for (var i = 0; i < text.length; i++) {
      var c = text[i];
      if (GSM.indexOf(c) >= 0) len += 1;
      else if (GSM_EXT.indexOf(c) >= 0) len += 2;
      else { gsm = false; break; }
    }
    if (gsm) return { enc: 'GSM-7', len: len, parts: len <= 160 ? 1 : Math.ceil(len / 153) };
    len = text.length;
    return { enc: 'UCS-2', len: len, parts: len <= 70 ? 1 : Math.ceil(len / 67) };
  }

  /* ---------- static map data ---------- */
  /* Real geography of Djebel Bargou (Siliana). Positions are pixels of map/bargou.jpg (about 9.5 m per pixel),
     projected from OpenStreetMap coordinates by tools/build_map.py. Sector outlines follow the forest on the imagery.
     Home and phone counts are demo values. */
  var ZONES = [
    { id: 'Z1', name: { fr: 'Ras Bargou', ar: 'رأس برقو', en: 'Ras Bargou' }, poly: [[880, 260], [1080, 120], [1400, 230], [1420, 470], [1150, 560], [930, 520]] },
    { id: 'Z2', name: { fr: 'Kef Bargou', ar: 'كاف برقو', en: 'Kef Bargou' }, poly: [[560, 650], [700, 450], [880, 260], [930, 520], [1000, 700], [760, 780]] },
    { id: 'Z3', name: { fr: 'Aïn Boussaadia', ar: 'عين بوسعدية', en: 'Ain Boussaadia' }, poly: [[930, 520], [1150, 560], [1420, 470], [1500, 700], [1300, 820], [1000, 700]] },
    { id: 'Z4', name: { fr: 'Ksar Lemsa', ar: 'قصر لمسة', en: 'Ksar Lemsa' }, poly: [[1420, 470], [1650, 520], [1640, 800], [1500, 960], [1300, 820], [1500, 700]] },
    { id: 'Z5', name: { fr: 'Jebel er Rous', ar: 'جبل الروس', en: 'Jebel er Rous' }, poly: [[1000, 700], [1300, 820], [1500, 960], [1250, 1080], [1000, 1231], [820, 1150], [760, 780]] },
    { id: 'Z6', name: { fr: 'Aïn Zekkar', ar: 'عين زكار', en: 'Ain Zekkar' }, poly: [[400, 830], [560, 650], [760, 780], [820, 1150], [700, 1231], [400, 1150], [330, 1000]] }
  ];
  var HAMLETS = [
    { id: 'H1', name: { fr: 'Aïn Boussaadia', ar: 'عين بوسعدية', en: 'Ain Boussaadia' }, x: 1172, y: 715, homes: 25, phones: 61 },
    { id: 'H2', name: { fr: 'Ksar Lemsa', ar: 'قصر لمسة', en: 'Ksar Lemsa' }, x: 1672, y: 913, homes: 12, phones: 28 },
    { id: 'H3', name: { fr: 'Bargou', ar: 'برقو', en: 'Bargou' }, x: 490, y: 218, homes: 40, phones: 97, town: true },
    { id: 'H4', name: { fr: 'Dhamen El Karoub', ar: 'ضامن الخروب', en: 'Dhamen El Karoub' }, x: 1528, y: 406, homes: 18, phones: 35 },
    { id: 'H5', name: { fr: 'Aïn Zekkar', ar: 'عين زكار', en: 'Ain Zekkar' }, x: 219, y: 1002, homes: 30, phones: 64 }
  ];
  var PEAKS = [
    { name: { fr: 'Djebel Bargou', ar: 'جبل برقو', en: 'Djebel Bargou' }, x: 886, y: 591, ele: 1268 },
    { name: { fr: 'Djebel er Rous', ar: 'جبل الروس', en: 'Djebel er Rous' }, x: 871, y: 1081, ele: 811 }
  ];
  /* Road names used in routes and evacuation; the drawn roads come from OpenStreetMap (map/bargou.js). */
  var ROADS = [
    { id: 'R1', name: { fr: 'route RL719', ar: 'الطريق RL719', en: 'RL719 road' } },
    { id: 'R2', name: { fr: 'route de Ksar Lemsa', ar: 'طريق قصر لمسة', en: 'Ksar Lemsa road' } },
    { id: 'R3', name: { fr: 'piste forestière', ar: 'المسلك الغابي', en: 'forest track' } },
    { id: 'R4', name: { fr: 'piste de Dhamen El Karoub', ar: 'مسلك ضامن الخروب', en: 'Dhamen El Karoub track' } }
  ];

  /* Land parcels from the cadastre (demo outlines, map pixels). A landowner owns parcels, not a whole
     sector: distances, alerts and SMS are worked out from the parcel's own outline. The administrator
     assigns them to accounts; parcels with no owner yet are listed for that. */
  var PARCELS = [
    { id: 'P1', owner: 'o1', use: 'olive', poly: [[1528, 612], [1574, 598], [1598, 622], [1592, 660], [1552, 672], [1522, 648]],
      name: { fr: 'Oliveraie de Ksar Lemsa', ar: 'زيتونة قصر لمسة', en: 'Ksar Lemsa olive grove' } },
    { id: 'P2', owner: 'o1', use: 'crop', poly: [[494, 872], [540, 866], [556, 900], [536, 930], [500, 926]],
      name: { fr: "Champ d'Aïn Zekkar", ar: 'حقل عين زكار', en: 'Ain Zekkar field' } },
    { id: 'P3', owner: null, use: 'olive', poly: [[1188, 688], [1236, 684], [1246, 726], [1200, 740]],
      name: { fr: 'Oliveraie Ben Salah', ar: 'زيتونة بن صالح', en: 'Ben Salah olive grove' } },
    { id: 'P4', owner: null, use: 'forest', poly: [[1478, 418], [1528, 428], [1524, 470], [1476, 462]],
      name: { fr: 'Bois de Dhamen El Karoub', ar: 'غابة ضامن الخروب', en: 'Dhamen El Karoub wood' } }
  ];
  var OWNER_NEAR_PX = 3000 / ((window.BASEMAP || {}).m_per_px || 9.5);   // owners are told within 3 km of their parcel

  function node(id, zone, x, y, extra) {
    var n = { id: id, zone: zone, x: x, y: y, level: 1, battery: 70 + ((id.charCodeAt(2) * 7) % 28),
      rssi: -78 - ((id.charCodeAt(2) * 5) % 30), lost: (id.charCodeAt(2) % 4), fw: '1.3.2', model: 'smoke-v4',
      last: now() - 4000 - ((id.charCodeAt(2) * 3137) % 40000) };
    for (var k in extra) n[k] = extra[k];
    return n;
  }

  /* ---------- what each box measures, sampled every 30 s and kept for two hours ----------
     Smoke (PM2.5, µg/m³), gas (CO, ppm), air temperature (°C), humidity (%), IR flame index (0-100),
     thermal camera hottest pixel (°C), battery (%), radio signal (dBm). Simulated here: a quiet day with
     its daily swing, then a plume at a box with a pending alert and much more at a burning fire. The node
     takes the real values from the packets (node/README.md). */
  var TM_STEP = 30e3, TM_KEEP = 240, METRICS = ['pm', 'co', 't', 'rh', 'ir', 'th', 'bat', 'rssi'];
  function noise(seed, i) { var x = Math.sin(seed * 12.9898 + i * 78.233) * 43758.5453; return x - Math.floor(x); }
  function ramp(dt) { return Math.max(0, Math.min(1, dt / 15e3)); }   // smoke reaches a box within about 15 s
  function heatAt(n, ts) {
    var e = 0;
    S.fires.forEach(function (f) { if (f.node === n.id && f.status === 'active' && ts >= f.ts - 15e3) e = Math.max(e, (f.phase === 'contained' ? .3 : 1) * ramp(ts - f.ts + 15e3)); });
    S.alerts.forEach(function (a) {
      if (a.node === n.id && ts >= a.ts && (a.status === 'pending' || a.status === 'planned_burn')) e = Math.max(e, (a.status === 'planned_burn' ? .45 : .25 + (a.plume || 40) / 250) * ramp(ts - a.ts));
    });
    return e;
  }
  function reading(n, ts, e) {
    var c = n.id.charCodeAt(2), i = Math.floor(ts / TM_STEP), dt = new Date(ts), h = dt.getHours() + dt.getMinutes() / 60;
    var d = Math.sin((h - 9) / 24 * 2 * Math.PI);
    function r(k) { return noise(c * 7 + k, i); }
    var t = 21 + 8 * d + (c % 3) - 1 + (r(1) - .5) * .8 + 6 * e;
    return {
      pm: Math.round(8 + 3 * d + r(2) * 5 + 320 * e * (.85 + .3 * r(3))),
      co: Math.round((.35 + .2 * r(4) + 32 * e * (.85 + .3 * r(5))) * 10) / 10,
      t: Math.round(t * 10) / 10,
      rh: Math.round(Math.max(8, 46 - 16 * d + (r(6) - .5) * 4 - 14 * e)),
      ir: Math.round(Math.min(100, 1 + r(7) * 3 + 90 * e * (.9 + .2 * r(8)))),
      th: Math.round(t + 5 + 11 * Math.max(0, d) + r(9) * 2 + 240 * e * (.85 + .3 * r(10))),
      bat: n.battery,
      rssi: Math.round(n.rssi + (r(11) - .5) * 6)
    };
  }
  function lastRead(v) { return { pm: v.pm, co: v.co, t: v.t, rh: v.rh, ir: v.ir, th: v.th }; }
  function telemetryInit(nodes, t) {
    var end = Math.floor(t / TM_STEP) * TM_STEP, T = { step: TM_STEP, end: end, series: {} };
    nodes.forEach(function (n) {
      var s = T.series[n.id] = {};
      METRICS.forEach(function (k) { s[k] = []; });
      for (var j = TM_KEEP - 1; j >= 0; j--) { var v = reading(n, end - j * TM_STEP, 0); METRICS.forEach(function (k) { s[k].push(v[k]); }); }
      n.read = lastRead(reading(n, end, 0));
    });
    return T;
  }
  function sampleTelemetry(t) {
    var T = S.telemetry, any = false, guard = 0;
    while (T.end + TM_STEP <= t && guard++ < TM_KEEP) {
      T.end += TM_STEP; any = true;
      S.nodes.forEach(function (n) {
        var s = T.series[n.id]; if (!s) return;
        var quiet = n.silent && T.end - n.last > TM_STEP, v = quiet ? null : reading(n, T.end, heatAt(n, T.end));
        METRICS.forEach(function (k) { s[k].push(v ? v[k] : null); if (s[k].length > TM_KEEP) s[k].shift(); });
        if (v) n.read = lastRead(v);
      });
    }
    if (T.end + TM_STEP <= t) T.end = Math.floor(t / TM_STEP) * TM_STEP;   // asleep for hours: carry on from now
    return any;
  }

  function initial() {
    var t = now();
    return {
      v: 1,
      mode: 'demo',
      updated: t,
      weather: { fwi: 41, danger: 2, wind_kmh: 28, wind_to: 120 },
      // where response teams leave from (demo: Bargou town centre; use the real civil-protection post)
      base: { x: 498, y: 226, name: { fr: 'Caserne de Bargou', ar: 'ثكنة برقو', en: 'Bargou station' } },
      zones: ZONES.map(function (z) { return { id: z.id, name: z.name, poly: z.poly, level: 1 }; }),
      hamlets: HAMLETS,
      roads: ROADS,
      central: { id: 'C0', x: 520, y: 245 },
      peaks: PEAKS,
      drone: { x: 520, y: 245, status: 'home', target: null },
      siren: false,
      nodes: [
        // seven boxes in the field, one per sector and two in Ksar Lemsa (Z4)
        node('N01', 'Z1', 980, 330), node('N02', 'Z2', 790, 515), node('N03', 'Z3', 1065, 615),
        node('N04', 'Z6', 520, 900), node('N05', 'Z5', 1120, 940), node('N06', 'Z4', 1545, 760), node('N07', 'Z4', 1580, 560)
      ],
      telemetry: null,     // filled by start(): readings of every box, for the technician
      cameras: [camera(t)],
      alerts: [],
      fires: [],
      hotspots: [],          // NASA FIRMS satellite detections, newest first
      firms: { status: 'off', origin: null, updated: null, last_pass: null, error: null },
      resident: [],
      messages: [],
      held: 0,
      next_update: null,
      burns: [{ id: 'B1', node: 'N04', zone: 'Z6', parcel: 'P2', start: t - 3600e3, end: t + 3 * 3600e3, by: 'o1', ts: t - 26 * 3600e3,
        status: 'approved', decided_by: 'u2', decided_at: t - 20 * 3600e3, note: '' }],
      reports: [],           // smoke or fire reported by landowners
      parcels: PARCELS.map(function (p) {
        return { id: p.id, name: p.name, owner: p.owner, use: p.use, poly: p.poly, ha: areaHa(p.poly), zone: zoneNear(polyCentre(p.poly)) };
      }),
      tests: [],             // chain tests run by the technician, newest first
      audit: [],
      users: [], accounts: []
    };
  }
  /* ---------- the lookout camera (ESP32-CAM on the Djebel Bargou mast) ----------
     The demo has no camera: the screen draws simulated footage from the clips, and says so. */
  var CLIP_BEFORE = 60e3, CLIP_MIN = 300e3, CLIP_MAX = 2 * 3600e3;
  function camera(t) {
    var c = { id: 'CAM1', name: { fr: 'Vigie du Djebel Bargou', ar: 'مرصد جبل برقو', en: 'Djebel Bargou lookout' }, x: 886, y: 591, dir: 110, fov: 90,
      range_m: 9000, every_s: 5, keep_h: 24, clip_days: 30, zone: 'Z2', sim: true, online: true, last: null, rec: [], clips: [] };
    // two earlier clips, so there is old footage to look at: a cue at N07 cleared as dust, and yesterday's
    // smoke at N05 that turned out to be a stubble fire
    function past(id, node, kind, x, y, ago, len) {
      var t0 = t - ago;
      return { id: 'V' + id, src: id, kind: kind, node: node, zone: node === 'N07' ? 'Z4' : 'Z5', x: x, y: y, t0: t0, from: t0 - CLIP_BEFORE, to: t0 + len, view: true, n: Math.round((len + CLIP_BEFORE) / 1000) };
    }
    c.clips = [past('E097', 'N07', 'smoke', 1580, 560, 3 * 3600e3 + 10 * 60e3, 7 * 60e3), past('E094', 'N05', 'burn', 1130, 930, 27 * 3600e3, 18 * 60e3)];
    return c;
  }
  function inView(cam, p) {
    var d = (bearing(cam, p) - cam.dir + 540) % 360 - 180;
    return Math.abs(d) <= cam.fov / 2 && dist(cam, p) * BMAP.m_per_px <= cam.range_m;
  }
  /* one clip per alert (or fire without an alert): from a minute before it until it is over, 5 min to 2 h */
  function camClips(t) {
    var src = [], byAlert = {};
    S.fires.forEach(function (f) { if (f.alert) byAlert[f.alert] = f; });
    S.alerts.forEach(function (a) {
      var f = byAlert[a.id], p = a.x != null ? a : byId(S.nodes, a.node); if (!p) return;
      src.push({ id: 'V' + a.id, o: a, p: p, active: a.status === 'pending' || a.status === 'planned_burn' || !!(f && f.status === 'active'),
        kind: f ? 'fire' : a.status === 'planned_burn' ? 'burn' : 'smoke', node: a.node });
    });
    S.fires.forEach(function (f) { if (!f.alert) src.push({ id: 'V' + f.id, o: f, p: f, active: f.status === 'active', kind: 'fire', node: f.node }); });
    (S.cameras || []).forEach(function (cam) {
      src.forEach(function (x) {
        var c = byId(cam.clips, x.id);
        if (!c) {
          if (!x.active || x.o.ts < t - 10 * 60e3) return;
          c = { id: x.id, src: x.o.id, kind: x.kind, node: x.node, zone: x.o.zone, x: x.p.x, y: x.p.y, t0: x.o.ts, from: x.o.ts - CLIP_BEFORE, to: null, view: inView(cam, x.p), n: 0 };
          cam.clips.unshift(c);
        }
        if (c.to == null && c.kind !== x.kind) c.kind = x.kind;
        if (c.to == null && (!x.active || t - c.t0 >= CLIP_MAX)) c.to = Math.min(Math.max(t, c.t0 + CLIP_MIN), c.t0 + CLIP_MAX);
      });
      cam.clips.forEach(function (c) { c.n = Math.round((Math.min(c.to || t, t) - c.from) / 1000); });
      cam.clips = cam.clips.filter(function (c) { return (c.to || t) >= t - cam.clip_days * 86400e3; }).slice(0, 300);
    });
  }
  function areaHa(poly) {
    var a = 0, m = (window.BASEMAP || {}).m_per_px || 9.5;
    for (var i = 0, j = poly.length - 1; i < poly.length; j = i++) a += (poly[j][0] + poly[i][0]) * (poly[j][1] - poly[i][1]);
    return Math.round(Math.abs(a / 2) * m * m / 1000) / 10;
  }
  function polyCentre(poly) {
    var x = 0, y = 0; poly.forEach(function (p) { x += p[0]; y += p[1]; });
    return { x: x / poly.length, y: y / poly.length };
  }
  /* distance from a point to a parcel outline, 0 inside */
  function polyDist(p, poly) {
    if (inPoly(p, poly)) return 0;
    var best = Infinity;
    for (var i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      var ax = poly[j][0], ay = poly[j][1], bx = poly[i][0], by = poly[i][1], dx = bx - ax, dy = by - ay;
      var u = Math.max(0, Math.min(1, ((p.x - ax) * dx + (p.y - ay) * dy) / (dx * dx + dy * dy)));
      best = Math.min(best, Math.hypot(p.x - ax - u * dx, p.y - ay - u * dy));
    }
    return best;
  }
  /* owners with a parcel close to a place: they get the owner SMS, nobody else */
  function ownersNear(p) {
    var out = [];
    S.parcels.forEach(function (q) { if (q.owner && out.indexOf(q.owner) < 0 && polyDist(p, q.poly) <= OWNER_NEAR_PX) out.push(q.owner); });
    return out;
  }
  function refreshAccounts() { S.users = ACCOUNTS.map(publicAccount); S.accounts = ACCOUNTS.map(adminAccount); }

  /* ---------- accounts and sessions (the central node does this in the real system) ----------
     Demo only: the passwords are in clear in this file. The node stores a salted hash per
     account (PBKDF2), limits wrong tries, and checks the session's role on every action.
     The role comes with the account: nobody chooses it at sign-in. */
  var DEFAULT_ACCOUNTS = [
    { id: 'u1', username: 'sami.b', password: 'sami2026', name: 'Sami B.', role: 'civil' },
    { id: 'u2', username: 'leila.m', password: 'leila2026', name: 'Leila M.', role: 'ranger' },
    { id: 'u3', username: 'karim.h', password: 'karim2026', name: 'Karim H.', role: 'municipal' },
    { id: 'o1', username: 'hedi.t', password: 'hedi2026', name: 'Hédi T.', role: 'owner', phone: '+21698123456', sms_lang: 'ar',
      contacts: [{ id: 'c1', name: 'Mounir T.', phone: '+21655432100', lang: 'fr' }] },
    { id: 't1', username: 'nour.a', password: 'nour2026', name: 'Nour A.', role: 'tech' },
    // account administration is a role of its own: it sees no alert and cannot act on one
    { id: 'a1', username: 'rania.k', password: 'rania2026', name: 'Rania K.', role: 'admin' }
  ];
  var ROLES = ['civil', 'ranger', 'municipal', 'tech', 'owner', 'admin'];
  /* Accounts created or changed in the demo are kept in this browser, like the node keeps them in flash. */
  var ACC_KEY = 'wt.demo.accounts.v4';
  function loadAccounts() {
    try { var a = JSON.parse(localStorage.getItem(ACC_KEY) || 'null'); if (a && a.length) return a; } catch (e) { /* ignored */ }
    return DEFAULT_ACCOUNTS.map(function (a) { var o = {}; for (var k in a) o[k] = a[k]; return o; });
  }
  function saveAccounts() {
    localStorage.setItem(ACC_KEY, JSON.stringify(ACCOUNTS));
    var own = {}; PARCELS.forEach(function (p) { own[p.id] = p.owner; });
    localStorage.setItem(ACC_KEY + '.parcels', JSON.stringify(own));
    if (S) refreshAccounts();
  }
  var ACCOUNTS = loadAccounts();
  (function () {  // parcel owners saved with the accounts
    try { var own = JSON.parse(localStorage.getItem(ACC_KEY + '.parcels') || 'null'); if (own) PARCELS.forEach(function (p) { if (p.id in own) p.owner = own[p.id]; }); } catch (e) { /* ignored */ }
  })();
  /* Who may do what. Response roles act on alerts; the technician runs chain tests and sees the
     response view read-only; the administrator only manages accounts, and sees no operations
     (separation of duties: nobody on alert duty can create or reset accounts). Everyone can change
     their own password. Someone who must change it can do nothing else first. */
  var CAN_ACT = { civil: 1, ranger: 1, municipal: 1 };
  var RULES = { confirm: 'act', reject: 'act', rank: 'act', approve: 'act', burn_decide: 'act', fire_contain: 'act', fire_reopen: 'act', fire_out: 'act', chain_test: 'test',
    burn_declare: 'own', burn_cancel: 'own', report: 'own', contact_self: 'own', contact_add: 'own', contact_remove: 'own',
    user_create: 'admin', user_update: 'admin', user_reset: 'admin', password_change: 'self' };
  var MAX_TRIES = 5, LOCK_S = 30, SESSION_H = 12, MIN_PASS = 8;
  function publicAccount(a) {
    var o = { id: a.id, name: a.name, role: a.role };
    if (a.must_change) o.must_change = true;
    return o;
  }
  /* what an administrator sees: never the password */
  function adminAccount(a) {
    return { id: a.id, username: a.username, name: a.name, role: a.role, disabled: !!a.disabled,
      must_change: !!a.must_change, created: a.created || null, last_login: a.last_login || null,
      last_seen: a.last_seen || a.last_login || null, online: online(a) };
  }
  /* someone is online while one of their screens is open: a screen checks in at least every minute */
  var SEEN_EVERY = 60e3, ONLINE_FOR = 2.5 * 60e3;
  function online(a) {
    if (a.disabled || !a.last_seen || now() - a.last_seen > ONLINE_FOR) return false;
    var ss = sessions(); for (var k in ss) if (ss[k].user === a.id && ss[k].exp > now()) return true;
    return false;
  }
  function seen(acc, force) {
    if (!force && acc.last_seen && now() - acc.last_seen < SEEN_EVERY) return;
    acc.last_seen = now(); saveAccounts();
  }
  function sessions() { try { return JSON.parse(localStorage.getItem('wt.demo.sessions') || '{}'); } catch (e) { return {}; } }
  function saveSessions(x) { localStorage.setItem('wt.demo.sessions', JSON.stringify(x)); }
  function dropSessions(userId) {
    var ss = sessions(); for (var k in ss) if (ss[k].user === userId) delete ss[k]; saveSessions(ss);
  }
  var tries = {};
  function token() {
    var a = new Uint8Array(16); (window.crypto || {}).getRandomValues ? crypto.getRandomValues(a) : a.forEach(function (_, i) { a[i] = Math.random() * 256; });
    return Array.prototype.map.call(a, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }
  /* temporary password: easy to read out and type, no look-alike letters (l, 1, o, 0) */
  function tempPassword() {
    var L = 'abcdefghjkmnpqrstuvwxyz', D = '23456789', a = new Uint8Array(10);
    (window.crypto || {}).getRandomValues ? crypto.getRandomValues(a) : a.forEach(function (_, i) { a[i] = Math.random() * 256; });
    function pick(set, i) { return set[a[i] % set.length]; }
    return pick(L, 0) + pick(L, 1) + pick(L, 2) + pick(L, 3) + '-' + pick(D, 4) + pick(D, 5) + pick(D, 6) + pick(D, 7) + '-' + pick(L, 8) + pick(L, 9);
  }
  /* Same answer and same delay for an unknown username and a wrong password, so the screen
     never reveals which accounts exist. Wrong tries are counted per username, existing or not.
     A disabled account is only reported once the right password is given. */
  function loginNow(username, password) {
    var name = String(username || '').trim().toLowerCase();
    var acc = ACCOUNTS.filter(function (a) { return a.username === name; })[0];
    var tr = tries[name] || (tries[name] = { n: 0, until: 0 });
    if (tr.until > now()) return { ok: false, locked: Math.ceil((tr.until - now()) / 1000) };
    if (!acc || acc.password !== password) {
      tr.n++;
      if (tr.n >= MAX_TRIES) {
        tr.n = 0; tr.until = now() + LOCK_S * 1000;
        if (S) { audit('system', 'a_locked', { x: name.slice(0, 32) }); changed(); }  // the administrator sees repeated wrong passwords
        return { ok: false, locked: LOCK_S };
      }
      return { ok: false };
    }
    tr.n = 0;
    if (acc.disabled) return { ok: false, disabled: true };
    var ss = sessions(), tk = token(), exp = now() + SESSION_H * 3600e3;
    ss[tk] = { user: acc.id, exp: exp }; saveSessions(ss);
    acc.last_login = acc.last_seen = now(); saveAccounts();
    if (S) { audit(acc.id, 'a_login'); changed(); }
    return { ok: true, token: tk, exp: exp, user: publicAccount(acc) };
  }
  function login(username, password) {
    return new Promise(function (res) { setTimeout(function () { res(loginNow(username, password)); }, 400); });
  }
  function resume(tk) {
    var ss = sessions(), x = ss[tk];
    if (!x || x.exp < now()) { if (x) { delete ss[tk]; saveSessions(ss); } return { ok: false }; }
    var acc = byId(ACCOUNTS, x.user);
    if (!acc || acc.disabled) return { ok: false };
    seen(acc);
    return { ok: true, token: tk, exp: x.exp, user: publicAccount(acc) };
  }
  function logout(tk) {
    var ss = sessions(), x = ss[tk];
    if (x) {
      delete ss[tk]; saveSessions(ss);
      var acc = byId(ACCOUNTS, x.user); if (acc) seen(acc, true);
      if (S) { refreshAccounts(); audit(x.user, 'a_logout'); changed(); }
    }
  }
  /* an action is only run for a valid session whose account allows it */
  function allowed(tk, type) {
    var x = sessions()[tk]; if (!x || x.exp < now()) return null;
    var acc = byId(ACCOUNTS, x.user), r = RULES[type];
    if (!acc || acc.disabled || !r) return null;
    if (acc.must_change && r !== 'self') return null;
    if (r === 'self' || (r === 'act' && CAN_ACT[acc.role]) || (r === 'test' && acc.role === 'tech') || (r === 'own' && acc.role === 'owner') || (r === 'admin' && acc.role === 'admin')) return acc.id;
    return null;
  }

  /* ---------- account management (administrators) ----------
     A forgotten password is never sent or shown again: the administrator resets it, the system makes a
     temporary one, shown once, to give in person; the person must choose their own at the next sign-in. */
  function cleanName(s) { return String(s || '').replace(/\s+/g, ' ').trim().slice(0, 60); }
  function setParcels(userId, ids) {
    S.parcels.forEach(function (p) {
      var want = ids.indexOf(p.id) >= 0;
      if (want && (!p.owner || p.owner === userId)) p.owner = userId;
      else if (!want && p.owner === userId) p.owner = null;
    });
    PARCELS.forEach(function (p) { p.owner = byId(S.parcels, p.id).owner; });
  }
  var accountActions = {
    user_create: function (a, admin) {
      var u = a.user || {}, username = String(u.username || '').trim().toLowerCase(), name = cleanName(u.name);
      if (!/^[a-z0-9][a-z0-9._-]{2,31}$/.test(username)) return { ok: false, error: 'username_bad' };
      if (ACCOUNTS.some(function (x) { return x.username === username; })) return { ok: false, error: 'username_taken' };
      if (!name) return { ok: false, error: 'name_empty' };
      if (ROLES.indexOf(u.role) < 0) return { ok: false, error: 'role_bad' };
      var id = (u.role === 'owner' ? 'o' : u.role === 'tech' ? 't' : u.role === 'admin' ? 'a' : 'u') + (100 + seq++), pw = tempPassword();
      ACCOUNTS.push({ id: id, username: username, password: pw, name: name, role: u.role, must_change: true, created: now() });
      if (u.role === 'owner') setParcels(id, u.parcels || []);
      saveAccounts();
      audit(admin, 'a_user_new', { x: name });
      return { ok: true, id: id, username: username, name: name, password: pw };
    },
    user_update: function (a, admin) {
      var acc = byId(ACCOUNTS, a.user); if (!acc) return { ok: false, error: 'unknown' };
      var self = acc.id === admin;
      // nobody can lock themselves out: no disabling your own account or leaving the administrator role
      if (self && (a.disabled || (a.role != null && a.role !== 'admin'))) return { ok: false, error: 'self' };
      if (a.name != null) { var n = cleanName(a.name); if (!n) return { ok: false, error: 'name_empty' }; acc.name = n; }
      if (a.role != null) { if (ROLES.indexOf(a.role) < 0) return { ok: false, error: 'role_bad' }; acc.role = a.role; }
      if (acc.role === 'owner' && a.parcels) setParcels(acc.id, a.parcels);
      if (acc.role !== 'owner') setParcels(acc.id, []);
      if (a.disabled != null && !!a.disabled !== !!acc.disabled) {
        acc.disabled = !!a.disabled;
        if (acc.disabled) dropSessions(acc.id);
        audit(admin, acc.disabled ? 'a_user_off' : 'a_user_on', { x: acc.name });
      } else audit(admin, 'a_user_edit', { x: acc.name });
      saveAccounts();
      return { ok: true };
    },
    user_reset: function (a, admin) {
      var acc = byId(ACCOUNTS, a.user); if (!acc) return { ok: false, error: 'unknown' };
      acc.password = tempPassword(); acc.must_change = true;
      delete tries[acc.username];
      dropSessions(acc.id);  // signed out everywhere: whoever knew the old password is out
      saveAccounts();
      audit(admin, 'a_user_reset', { x: acc.name });
      return { ok: true, id: acc.id, username: acc.username, name: acc.name, password: acc.password };
    },
    password_change: function (a, user) {
      var acc = byId(ACCOUNTS, user), pw = String(a.new || '');
      if (!acc.must_change && acc.password !== a.old) return { ok: false, error: 'old_bad' };
      if (pw.length < MIN_PASS) return { ok: false, error: 'too_short' };
      var low = pw.toLowerCase(), first = acc.username.split(/[._-]/)[0];
      if (low.indexOf(acc.username) >= 0 || (first.length >= 4 && low.indexOf(first) >= 0)) return { ok: false, error: 'is_username' };
      if (pw === acc.password) return { ok: false, error: 'same' };
      acc.password = pw; acc.must_change = false;
      saveAccounts();
      audit(user, 'a_pass');
      return { ok: true };
    }
  };

  /* ---------- landowners: their SMS recipients, burn requests, smoke reports ---------- */
  /* usual reasons to refuse a burn, sent to the owner in their own language */
  var BURN_NO = {
    danger: { fr: "danger d'incendie trop élevé", ar: 'خطر الحرائق مرتفع جدًا' },
    wind: { fr: 'vent fort annoncé', ar: 'رياح قوية متوقعة' },
    crews: { fr: 'aucune équipe libre pour surveiller', ar: 'لا يوجد فريق متاح للمراقبة' }
  };
  var MAX_CONTACTS = 5, BURN_MAX_H = 8, BURN_AHEAD_D = 14, REPORT_EVERY_S = 300;
  /* Tunisian mobile numbers: +216 and 8 digits; 8 digits alone or 00216 are accepted and rewritten */
  function phone(s) {
    var p = String(s || '').replace(/[\s.()-]/g, '');
    if (/^\d{8}$/.test(p)) p = '+216' + p;
    if (/^00216\d{8}$/.test(p)) p = '+' + p.slice(2);
    return /^\+216[2-9]\d{7}$/.test(p) ? p : null;
  }
  function cleanNote(s) { return String(s || '').replace(/\s+/g, ' ').trim().slice(0, 140); }
  function nearestNode(p) { return S.nodes.slice().sort(function (a, b) { return dist(a, p) - dist(b, p); })[0]; }
  function dm(ts) { var d = new Date(ts); return ('0' + d.getDate()).slice(-2) + '/' + ('0' + (d.getMonth() + 1)).slice(-2); }
  /* a message to one owner only (their own phone, not their contacts): the answer to their request */
  function tellOwner(acc, prio, ar, fr, ref) {
    var l = acc.sms_lang === 'fr' ? 'fr' : 'ar';
    queue(prio, 'owner', 1, l, l === 'fr' ? gsmSafe(fr) : ar, { owners: [acc.id], ref: ref, direct: true });
  }
  var ownerActions = {
    contact_self: function (a, user) {
      var acc = byId(ACCOUNTS, user), p = phone(a.phone);
      if (!p) return { ok: false, error: 'phone_bad' };
      if (a.sms_lang !== 'ar' && a.sms_lang !== 'fr') return { ok: false, error: 'lang_bad' };
      acc.phone = p; acc.sms_lang = a.sms_lang; saveAccounts();
      audit(user, 'a_contacts');
      return { ok: true };
    },
    contact_add: function (a, user) {
      var acc = byId(ACCOUNTS, user), list = acc.contacts || (acc.contacts = []), p = phone(a.phone), name = cleanName(a.name);
      if (list.length >= MAX_CONTACTS) return { ok: false, error: 'too_many' };
      if (!name) return { ok: false, error: 'name_empty' };
      if (!p) return { ok: false, error: 'phone_bad' };
      if (p === acc.phone || list.some(function (c) { return c.phone === p; })) return { ok: false, error: 'phone_dup' };
      list.push({ id: 'c' + (100 + seq++), name: name, phone: p, lang: a.lang === 'fr' ? 'fr' : 'ar' });
      saveAccounts();
      audit(user, 'a_contacts');
      return { ok: true };
    },
    contact_remove: function (a, user) {
      var acc = byId(ACCOUNTS, user), before = (acc.contacts || []).length;
      acc.contacts = (acc.contacts || []).filter(function (c) { return c.id !== a.contact; });
      if (acc.contacts.length === before) return { ok: false, error: 'unknown' };
      saveAccounts();
      audit(user, 'a_contacts');
      return { ok: true };
    },
    /* A planned burn is a request: it only explains smoke once someone on duty has accepted it. */
    burn_declare: function (a, user) {
      var q = byId(S.parcels, a.parcel), t = now(), start = +a.start, end = +a.end;
      if (!q || q.owner !== user) return { ok: false, error: 'parcel_bad' };
      if (!start || !end) return { ok: false, error: 'time_bad' };
      if (start < t - 10 * 60e3) return { ok: false, error: 'past' };
      if (start > t + BURN_AHEAD_D * 24 * 3600e3) return { ok: false, error: 'too_far' };
      if (end <= start) return { ok: false, error: 'end_before' };
      if (end - start > BURN_MAX_H * 3600e3) return { ok: false, error: 'too_long' };
      var clash = S.burns.some(function (b) {
        return b.by === user && (b.status === 'declared' || b.status === 'approved') && b.start < end && b.end > start;
      });
      if (clash) return { ok: false, error: 'overlap' };
      var b = { id: 'B' + (100 + seq++), parcel: q.id, zone: q.zone, node: nearestNode(polyCentre(q.poly)).id, by: user, ts: t,
        start: start, end: end, note: cleanNote(a.note), status: 'declared' };
      S.burns.unshift(b);
      audit(user, 'a_burn_req', { x: b.id, p: q.id });
      return { ok: true, id: b.id };
    },
    burn_cancel: function (a, user) {
      var b = byId(S.burns, a.burn);
      if (!b || b.by !== user) return { ok: false, error: 'unknown' };
      if ((b.status !== 'declared' && b.status !== 'approved') || b.end < now()) return { ok: false, error: 'closed' };
      b.status = 'cancelled'; b.decided_at = now();
      audit(user, 'a_burn_cancel', { x: b.id });
      return { ok: true };
    },
    /* the person on duty accepts or refuses; the owner gets the answer by SMS in their language */
    burn_decide: function (a, user) {
      var b = byId(S.burns, a.burn); if (!b) return { ok: false, error: 'unknown' };
      if (b.status !== 'declared') return { ok: false, error: 'closed' };
      var code = BURN_NO[a.reason] ? a.reason : null, reason = code ? null : cleanNote(a.reason);
      if (!a.ok && !code && !reason) return { ok: false, error: 'reason_empty' };
      b.status = a.ok ? 'approved' : 'refused'; b.decided_by = user; b.decided_at = now();
      if (!a.ok) { if (code) b.reason_code = code; else b.reason = reason; }
      audit(user, a.ok ? 'a_burn_ok' : 'a_burn_no', { x: b.id });
      var acc = byId(ACCOUNTS, b.by), q = byId(S.parcels, b.parcel);
      if (acc && q) {
        var when = dm(b.start) + ' ' + hhmm(b.start) + '-' + hhmm(b.end);
        if (a.ok) tellOwner(acc, 1, 'PyroNet: تمت الموافقة على الحرق في ' + q.name.ar + ' يوم ' + when + '. احتفظوا بالماء قربكم ولا تحرقوا عند هبوب ريح قوية.',
          'PyroNet: brûlage ' + q.name.fr + ' le ' + when + ' ACCEPTÉ. Gardez de l\'eau à portée et ne brûlez pas par vent fort.', b.id);
        else tellOwner(acc, 1, 'PyroNet: رُفض طلب الحرق في ' + q.name.ar + ' يوم ' + when + '. السبب: ' + (code ? BURN_NO[code].ar : reason),
          'PyroNet: brûlage ' + q.name.fr + ' le ' + when + ' REFUSÉ. Motif: ' + (code ? BURN_NO[code].fr : reason), b.id);
      }
      return { ok: true };
    },
    /* Smoke or fire seen by a landowner: a pending alert for the people on duty, never an automatic
       escalation (nobody checked it yet). Next to an alert already being checked it adds a cue instead. */
    report: function (a, user) {
      var t = now(), last = S.reports.filter(function (r) { return r.by === user; })[0];
      if (last && t - last.ts < REPORT_EVERY_S * 1000) return { ok: false, error: 'too_soon', s: Math.ceil((last.ts + REPORT_EVERY_S * 1000 - t) / 1000) };
      var kind = a.kind === 'fire' ? 'fire' : 'smoke', p, q = null;
      if (a.parcel) {
        q = byId(S.parcels, a.parcel);
        if (!q || q.owner !== user) return { ok: false, error: 'parcel_bad' };
        p = polyCentre(q.poly);
      } else {
        p = { x: +a.x, y: +a.y };
        if (!(p.x >= 0 && p.y >= 0 && p.x <= BMAP.w && p.y <= BMAP.h)) return { ok: false, error: 'outside' };
      }
      var acc = byId(ACCOUNTS, user), n = nearestNode(p), zone = zoneNear(p), note = cleanNote(a.note);
      var r = { id: 'R' + (100 + seq++), by: user, ts: t, kind: kind, parcel: q ? q.id : null, x: Math.round(p.x), y: Math.round(p.y), note: note };
      var cue = ['cue_report_' + kind + (q ? '_p' : '_gps'), { u: acc.name, w: q ? q.name : '' }];
      var who = { id: user, name: acc.name, phone: acc.phone || null };
      var al = S.alerts.filter(function (x) {
        if (x.status !== 'pending') return false;
        var m = byId(S.nodes, x.node); return dist(x.x != null ? x : m, p) <= SAT_NEAR;
      })[0];
      if (al) {
        al.cues.push(cue); if (note) al.cues.push(['cue_note', { t: note }]);
        al.reports = (al.reports || []).concat(r.id);
        if (!al.reporter) al.reporter = who;
        if (!al.corroborated) {
          al.corroborated = true; al.score = fusion(al.node_score, al.fwi, true);
          if (!al.escalate_at && !al.source && al.score >= HIGH_CONFIDENCE) al.escalate_at = t + ESCALATE_AFTER_S * 1000;
        }
      } else {
        al = { id: 'E' + (100 + seq++), node: n.id, zone: zone, ts: t, level: 2, source: 'report', kind: kind, reporter: who, report: r.id, parcel: r.parcel, reports: [r.id], x: r.x, y: r.y,
          cues: [cue].concat(note ? [['cue_note', { t: note }]] : []).concat([['cue_report_near', { d: kmTxt(dist(n, p)), n: n.id }]]),
          node_score: kind === 'fire' ? 60 : 45, fwi: S.weather.fwi, corroborated: false, status: 'pending', thumbs: { cam: '', ir: '' }, escalate_at: null };
        al.score = fusion(al.node_score, al.fwi, false);
        S.alerts.unshift(al);
        n.level = Math.max(n.level, 2);
        setZone(zone, Math.max(2, (byId(S.zones, zone) || {}).level || 0));
        queue(2, 'rangers', 4, 'fr', 'PyroNet: NIVEAU 2 ' + (kind === 'fire' ? 'FEU' : 'FUMÉE') + ' SIGNALÉ(E) par un propriétaire, zone ' + zoneName(zone, 'fr') +
          ', près de ' + n.id + '. À vérifier sur Watchtower.', { ref: zone + ' · ' + n.id });
      }
      // an accepted burn under way next to the report: said plainly, the team decides
      var burn = S.burns.filter(function (b) { return b.status === 'approved' && b.start <= t && b.end >= t && b.node === n.id; })[0];
      if (burn && al.cues.every(function (c) { return c[0] !== 'cue_burn_here'; })) al.cues.push(['cue_burn_here', { p: byId(S.parcels, burn.parcel).name, a: hhmm(burn.start), b: hhmm(burn.end) }]);
      r.alert = al.id;
      S.reports.unshift(r);
      audit(user, 'a_report', { x: al.id });
      return { ok: true, id: r.id, alert: al.id };
    }
  };

  function byId(list, id) { for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i]; return null; }
  function zoneName(id, lang) { var z = byId(ZONES, id); return z ? z.name[lang] : id; }
  function audit(user, act, args) { S.audit.unshift({ ts: now(), user: user, act: act, args: args || {} }); }
  function setZone(id, lvl) { var z = byId(S.zones, id); if (z) z.level = lvl; }

  /* ---------- SMS (the real backend owns these templates; wording to co-design) ---------- */
  var FR_DIR = ['nord', 'nord-est', 'est', 'sud-est', 'sud', 'sud-ouest', 'ouest', 'nord-ouest'];
  var FR_AT = ['au nord', 'au nord-est', "à l'est", 'au sud-est', 'au sud', 'au sud-ouest', "à l'ouest", 'au nord-ouest'];
  var AR_AT = ['شمال', 'شمال شرق', 'شرق', 'جنوب شرق', 'جنوب', 'جنوب غرب', 'غرب', 'شمال غرب'];
  function d8(deg) { return Math.round((((deg % 360) + 360) % 360) / 45) % 8; }
  var FUEL_FR = { grass: 'herbe', scrub: 'maquis', pine: 'pinède' };

  function queue(prio, to, count, lang, text, extra) {
    var m = { id: 'M' + (seq++), ts: now(), prio: prio, to: to, count: count, lang: lang, text: text,
      status: 'queued', tries: 0 };
    var info = smsInfo(text);
    m.enc = info.enc; m.len = info.len; m.parts = info.parts;
    for (var k in extra) m[k] = extra[k];
    S.messages.unshift(m);
    return m;
  }

  /* Basic phones: letters outside GSM-7 (ï, â, ç...) would switch the whole SMS to UCS-2 (70 chars a part) */
  var GSM_FOLD = { 'â': 'a', 'ê': 'e', 'î': 'i', 'ï': 'i', 'ô': 'o', 'û': 'u', 'ë': 'e', 'ç': 'c', 'À': 'A', 'Â': 'A', 'È': 'E', 'Ê': 'E', 'Î': 'I', 'Ï': 'I', 'Ô': 'O', 'Û': 'U' };
  function gsmSafe(text) { return text.replace(/[âêîïôûëçÀÂÈÊÎÏÔÛ]/g, function (c) { return GSM_FOLD[c]; }); }

  /* Owner SMS: each owner's own phone plus the people they chose (family, a farm worker), each in the
     language they picked. One message per language; 'owners' says whose recipients it went to, so each
     owner's screen lists only what was sent to them. */
  function queueOwners(prio, ids, ar, fr, extra) {
    var by = { ar: [], fr: [] }, n = { ar: 0, fr: 0 };
    ids.forEach(function (id) {
      var acc = byId(ACCOUNTS, id); if (!acc) return;
      [{ lang: acc.sms_lang }].concat(acc.contacts || []).forEach(function (c) {
        var l = c.lang === 'fr' ? 'fr' : 'ar'; n[l]++; if (by[l].indexOf(id) < 0) by[l].push(id);
      });
    });
    var first = true;
    ['ar', 'fr'].forEach(function (l) {
      if (!n[l]) return;
      var x = { owners: by[l] }; for (var k in extra) x[k] = extra[k];
      if (!first) delete x.failFirst;
      queue(prio, 'owner', n[l], l, l === 'fr' ? gsmSafe(fr) : ar, x);
      first = false;
    });
  }

  function residentText(f, lang) {
    var h = byId(HAMLETS, f.hamlet), road = byId(ROADS, f.evac.road), to = byId(HAMLETS, f.evac.to);
    var from = bearing(h, f);
    // "the Dhamen El Karoub track to Dhamen El Karoub" says the place twice: keep the road only
    if (to && road.name.fr.indexOf(to.name.fr) >= 0) to = null;
    if (lang === 'ar') {
      return 'PyroNet: حريق مؤكد على بعد ' + f.dist_km + ' كم ' + AR_AT[d8(from)] + ' ' + h.name.ar +
        ' ويتجه نحوكم. غادروا الآن عبر ' + road.name.ar + (to ? ' إلى ' + to.name.ar : '') + '. اتبعوا الحماية المدنية.';
    }
    var de = /^[AEIOUÂÀÉÈÎÏ]/.test(h.name.fr) ? " d'" : ' de ';
    return gsmSafe('PyroNet: FEU CONFIRMÉ à ' + f.dist_km + ' km ' + FR_AT[d8(from)] + de + h.name.fr +
      ', il vient vers vous. Partez vite par la ' + road.name.fr + (to ? ' vers ' + to.name.fr : '') +
      '. Suivez la Protection civile');
  }

  function civilText() {
    var fires = liveFires().sort(function (a, b) { return a.rank - b.rank; });
    var parts = fires.map(function (f) {
      return 'P' + f.rank + ' ' + f.id + ' (' + FUEL_FR[f.fuel] + ', ' + f.homes + ' maisons' +
        (f.arrival != null ? ', ' + f.arrival + ' min' : '') + ')';
    });
    return 'PyroNet: ' + fires.length + (fires.length > 1 ? ' feux. ' : ' feu. ') + parts.join('. ') +
      '. Itinéraires sur Watchtower.';
  }

  /* ---------- geometry ---------- */
  function bearing(a, b) { // compass bearing from a to b
    var d = Math.atan2(b.x - a.x, -(b.y - a.y)) * 180 / Math.PI;
    return (d + 360) % 360;
  }
  /* Spread forecast as the ML engine is expected to return it: ellipses in map units. */
  function spread(f) {
    var th = f.heading * Math.PI / 180, ux = Math.sin(th), uy = -Math.cos(th);
    function e(min, len, wid, unc) {
      return { min: min, cx: f.x + ux * len * 0.45, cy: f.y + uy * len * 0.45, rx: len / 2 + 8, ry: wid / 2,
        rot: f.heading - 90, unc: unc };
    }
    var g = f.growth || 1;
    return [e(30, f.rate * 30 * g, f.rate * 12 * g, 0.2), e(60, f.rate * 60 * g, f.rate * 22 * g, 0.35)];
  }

  var FIRE_DEFS = {
    A: { x: 1040, y: 632, zone: 'Z3', node: 'N03', fuel: 'grass', homes: 25, people: 90, arrival: 19, hamlet: 'H1',
      heading: 115, rate: 3.8, intensity: 2, dist_km: 1.3,
      means: { tankers: 2, crews: 1 }, route: ['R1', 'R4'], evac: { dir: 20, road: 'R4', to: 'H4' },
      reasons: [['rs_homes', { n: 25 }], ['rs_fast'], ['rs_wind', { h: 'H1' }]] },
    C: { x: 1525, y: 775, zone: 'Z4', node: 'N06', fuel: 'scrub', homes: 12, people: 40, arrival: 34, hamlet: 'H2',
      heading: 140, rate: 2.8, intensity: 2, dist_km: 1.9,
      means: { tankers: 1, crews: 1 }, route: ['R1', 'R2'], evac: { dir: 215, road: 'R2', to: null },
      reasons: [['rs_homes', { n: 12 }], ['rs_scrub'], ['rs_wind', { h: 'H2' }]] },
    B: { x: 770, y: 540, zone: 'Z2', node: 'N02', fuel: 'pine', homes: 0, people: 0, arrival: null, hamlet: null,
      heading: 120, rate: 1.7, intensity: 3, dist_km: null,
      means: { tankers: 1, crews: 2, aerial: true }, route: ['R3'], evac: null,
      reasons: [['rs_nohomes'], ['rs_pine']] }
  };

  /* a fire confirmed from a landowner's report starts where it was reported; spread follows the wind
     until the first ground report says more */
  function reportFire(al) {
    var id = 'DEFGHJKLMN'.split('').filter(function (c) { return !byId(S.fires, c); })[0] || ('F' + seq++);
    FIRE_DEFS[id] = { x: al.x, y: al.y, zone: al.zone, node: al.node, fuel: 'scrub', homes: 0, people: 0, arrival: null, hamlet: null,
      heading: S.weather.wind_to, rate: 2.2, intensity: 1, dist_km: null, means: { tankers: 1, crews: 1 }, route: [], evac: null,
      reasons: [['rs_reported']] };
    return id;
  }
  function makeFire(id, alertId) {
    if (byId(S.fires, id) && byId(S.fires, id).status === 'active') return byId(S.fires, id);
    var d = FIRE_DEFS[id], f = { id: id, alert: alertId || null, status: 'active', ts: now(), growth: 1, overridden: null };
    for (var k in d) f[k] = d[k];
    f.spread = spread(f);
    S.fires.push(f);
    setZone(f.zone, 3);
    var n = byId(S.nodes, f.node); if (n) n.level = 3;
    rank();
    S.siren = true;
    if (!S.next_update) S.next_update = now() + UPDATE_EVERY_S * 1000;
    if (f.hamlet) {
      var h = byId(HAMLETS, f.hamlet);
      S.resident.push({ fire: id, hamlet: f.hamlet, phones: h.phones, approvals: [], status: 'draft',
        text: { fr: residentText(f, 'fr'), ar: residentText(f, 'ar') },
        info: { fr: smsInfo(residentText(f, 'fr')), ar: smsInfo(residentText(f, 'ar')) } });
    }
    return f;
  }

  /* Ranking stands in for the ML engine: people first, then time to reach them. */
  function rank() {
    var live = liveFires();
    S.fires.forEach(function (f) { if (f.status !== 'active') f.rank = null; });
    var manual = live.some(function (f) { return f.overridden; });
    if (manual) { // keep the operator's order, new fires at the end, no gap left by a fire that went out
      live.sort(function (a, b) { return (a.rank || 999) - (b.rank || 999); }).forEach(function (f, i) { f.rank = i + 1; });
      return;
    }
    live.sort(function (a, b) {
      if (b.people !== a.people && (a.people === 0 || b.people === 0)) return b.people - a.people;
      var ta = a.arrival == null ? 999 : a.arrival, tb = b.arrival == null ? 999 : b.arrival;
      return ta - tb;
    }).forEach(function (f, i) { f.rank = i + 1; });
  }

  function notifyConfirmed(f, alert) {
    var zfr = zoneName(f.zone, 'fr'), zar = zoneName(f.zone, 'ar'), ref = { ref: f.zone + ' · ' + f.node };
    queue(3, 'civil', 3, 'fr', civilText());
    queue(3, 'rangers', 4, 'fr', 'PyroNet: NIVEAU 3 FEU CONFIRMÉ, zone ' + zfr + ', capteur ' + f.node +
      '. Photo et itinéraire sur Watchtower.', ref);
    queue(3, 'rangers', 2, 'ar', 'PyroNet: المستوى 3 حريق مؤكد، منطقة ' + zar + '، المستشعر ' + f.node + '. الصورة والمسار على برج المراقبة.', ref);
    ownersFire(f, true);
  }
  /* every owner with a parcel within 3 km of a confirmed fire, and the people they chose */
  function ownersFire(f, failFirst) {
    queueOwners(3, ownersNear(f), 'PyroNet: تأكد حريق قرب قطعتكم في ' + zoneName(f.zone, 'ar') + '. ابتعدوا عنه واتبعوا تعليمات الحماية المدنية.',
      'PyroNet: FEU CONFIRMÉ près de votre parcelle, zone ' + zoneName(f.zone, 'fr') + '. Éloignez-vous du feu et suivez la Protection civile.',
      { failFirst: !!failFirst, ref: f.zone + ' · ' + f.node });
  }

  /* ---------- end of a fire ----------
     Contained: still on the map and in the list, watched, but no spread forecast and no siren.
     Out: off the map; sectors and sensors go back to what the remaining alerts and fires say. */
  function freeFireId() { return 'ABCDEFGHJKLMNPQRSTUVWXYZ'.split('').filter(function (c) { return !byId(S.fires, c); })[0] || ('F' + seq++); }
  function liveFires() { return S.fires.filter(function (f) { return f.status === 'active'; }); }
  function burning() { return liveFires().filter(function (f) { return f.phase !== 'contained'; }); }
  function relevel() {
    var base = S.weather.danger >= 1 ? 1 : 0;
    S.zones.forEach(function (z) { z.level = base; });
    S.nodes.forEach(function (n) { n.level = 1; });
    S.alerts.forEach(function (a) {
      if (a.status !== 'pending') return;
      setZone(a.zone, Math.max(2, byId(S.zones, a.zone) ? byId(S.zones, a.zone).level : 0));
      var n = byId(S.nodes, a.node); if (n) n.level = Math.max(n.level, 2);
    });
    liveFires().forEach(function (f) { setZone(f.zone, 3); var n = byId(S.nodes, f.node); if (n) n.level = 3; });
  }
  function fireCalm() {
    S.siren = burning().length > 0;
    if (!burning().length) S.next_update = null;
  }
  function teamSms(prio, fr, ar, f) {
    var ref = { ref: f.zone + ' · ' + f.node };
    queue(prio, 'civil', 3, 'fr', fr, ref);
    queue(prio, 'rangers', 4, 'fr', fr, ref);
    queue(prio, 'rangers', 2, 'ar', ar, ref);
  }

  /* ---------- actions (same names the real backend accepts over the WebSocket) ---------- */
  var actions = {
    confirm: function (a, user) {
      var al = byId(S.alerts, a.alert); if (!al || al.status !== 'pending') return;
      al.status = 'confirmed'; al.by = user; al.done = now();
      audit(user, a.auto ? 'a_auto' : 'a_confirm', { x: al.id });
      var id = al.fire || (al.source === 'report' ? reportFire(al) : 'A');
      // the same sensor after an earlier fire there went out: a new fire, with a new letter
      if (byId(S.fires, id) && byId(S.fires, id).status !== 'active') { var nid = freeFireId(); FIRE_DEFS[nid] = FIRE_DEFS[id]; id = nid; }
      var f = makeFire(id, al.id);
      notifyConfirmed(f, al);
      droneHome();
    },
    reject: function (a, user) {
      var al = byId(S.alerts, a.alert); if (!al || al.status !== 'pending') return;
      al.status = 'rejected'; al.by = user; al.reason = a.reason; al.done = now();
      audit(user, 'a_reject', { x: al.id, r: a.reason });
      setZone(al.zone, S.weather.danger >= 1 ? 1 : 0);
      var n = byId(S.nodes, al.node); if (n) n.level = 1;
      droneHome();
    },
    rank: function (a, user) {
      var list = liveFires().sort(function (x, y) { return x.rank - y.rank; });
      var i = list.findIndex(function (f) { return f.id === a.fire; });
      var j = a.dir === 'up' ? i - 1 : i + 1;
      if (i < 0 || j < 0 || j >= list.length) return;
      var r = list[i].rank; list[i].rank = list[j].rank; list[j].rank = r;
      list[i].overridden = user; list[j].overridden = user;
      audit(user, 'a_rank', { x: list[i].id, r: list[i].rank });
    },
    approve: function (a, user) {
      var r = S.resident.find(function (x) { return x.fire === a.fire; });
      if (!r || r.status !== 'draft' || r.approvals.indexOf(user) >= 0) return;
      r.approvals.push(user);
      audit(user, 'a_approve', { x: a.fire });
      if (r.approvals.length >= 2) {
        r.status = 'sent'; r.sent = now();
        audit('system', 'a_sent', { x: a.fire });
        var ar = Math.round(r.phones * 0.55);
        var fr0 = byId(S.fires, a.fire), rr = fr0 ? fr0.zone + ' · ' + fr0.node : '';
        queue(3, 'residents', ar, 'ar', r.text.ar, { hamlet: r.hamlet, ref: rr });
        queue(3, 'residents', r.phones - ar, 'fr', r.text.fr, { hamlet: r.hamlet, ref: rr });
      }
    },
    /* The team on the ground says the fire is contained, flared up again, or out. */
    fire_contain: function (a, user) {
      var f = byId(S.fires, a.fire);
      if (!f || f.status !== 'active') return { ok: false, error: 'closed' };
      if (f.phase === 'contained') return { ok: false, error: 'already' };
      f.phase = 'contained'; f.contained_at = now(); f.contained_by = user; f.spread = [];
      audit(user, 'a_contain', { x: f.id });
      fireCalm();
      teamSms(2, 'PyroNet: feu ' + f.id + ' MAITRISE, zone ' + zoneName(f.zone, 'fr') + '. Surveillance maintenue sur place.',
        'PyroNet: تمت السيطرة على الحريق ' + f.id + '، منطقة ' + zoneName(f.zone, 'ar') + '. تستمر المراقبة في المكان.', f);
      return { ok: true };
    },
    fire_reopen: function (a, user) {
      var f = byId(S.fires, a.fire);
      if (!f || f.status !== 'active' || f.phase !== 'contained') return { ok: false, error: 'closed' };
      delete f.phase; f.reopened_at = now(); f.reopened_by = user; f.spread = spread(f);
      audit(user, 'a_reopen', { x: f.id });
      fireCalm();
      if (!S.next_update) S.next_update = now() + UPDATE_EVERY_S * 1000;
      teamSms(3, 'PyroNet: NIVEAU 3 REPRISE du feu ' + f.id + ', zone ' + zoneName(f.zone, 'fr') + '. Voir Watchtower.',
        'PyroNet: المستوى 3 عودة اشتعال الحريق ' + f.id + '، منطقة ' + zoneName(f.zone, 'ar') + '. انظروا برج المراقبة.', f);
      return { ok: true };
    },
    fire_out: function (a, user) {
      var f = byId(S.fires, a.fire);
      if (!f || f.status !== 'active') return { ok: false, error: 'closed' };
      f.status = 'out'; f.out_at = now(); f.out_by = user; f.spread = [];
      // a resident alert nobody sent is no longer needed
      S.resident.forEach(function (r) { if (r.fire === f.id && r.status === 'draft') r.status = 'cancelled'; });
      audit(user, 'a_out', { x: f.id });
      rank(); relevel(); fireCalm();
      if (!liveFires().length && S.drone.status !== 'home') droneHome();
      teamSms(2, 'PyroNet: feu ' + f.id + ' ETEINT, zone ' + zoneName(f.zone, 'fr') + '.', 'PyroNet: أُطفئ الحريق ' + f.id + '، منطقة ' + zoneName(f.zone, 'ar') + '.', f);
      queueOwners(2, ownersNear(f), 'PyroNet: أُطفئ الحريق قرب قطعتكم في ' + zoneName(f.zone, 'ar') + '. شكرًا لحذركم.',
        'PyroNet: le feu près de votre parcelle, zone ' + zoneName(f.zone, 'fr') + ', est éteint. Merci de votre vigilance.', { ref: f.zone + ' · ' + f.node });
      return { ok: true };
    },
    /* Chain test, run by the technician: a TEST event goes through every link the real alerts use,
       and each link reports back. It never raises an alert, never moves the drone, and its SMS only
       goes to the test number. */
    chain_test: function (a, user) {
      var n = byId(S.nodes, a.node); if (!n) return { ok: false, error: 'unknown' };
      if (S.tests.some(function (x) { return x.status === 'running'; })) return { ok: false, error: 'busy' };
      var t = { id: 'T' + (100 + seq++), node: n.id, by: user, ts: now(), status: 'running', cur: 0, step_at: now(),
        steps: TEST_STEPS.map(function (k) { return { k: k, status: 'wait' }; }) };
      t.steps[0].status = 'run';
      S.tests.unshift(t); if (S.tests.length > 8) S.tests.length = 8;
      audit(user, 'a_test', { x: n.id });
      return { ok: true, id: t.id };
    }
  };
  /* radio: central node to sensor over LoRa; sensor: smoke chamber, camera, thermal, battery;
     central: the rules run on the TEST event; sms: the modem sends to the test number;
     screen: the dashboards receive the result. */
  var TEST_STEPS = ['radio', 'sensor', 'central', 'sms', 'screen'];
  function runTests(t) {
    S.tests.forEach(function (x) {
      if (x.status !== 'running' || t < x.step_at) return;
      var st = x.steps[x.cur], n = byId(S.nodes, x.node), el = t - x.step_at;
      function done(ok, info, wait) {
        st.status = ok ? 'ok' : 'fail'; st.ms = el; st.info = info || null;
        if (!ok) {
          x.steps.forEach(function (s) { if (s.status === 'wait') s.status = 'skip'; });
          x.status = 'failed'; x.end = t; x.fail = st.k;
          if (n) n.test = { ts: t, ok: false, id: x.id, step: st.k };
          audit('system', 'a_test_fail', { x: x.node, s: st.k });
          return;
        }
        x.cur++;
        if (x.cur >= x.steps.length) {
          x.status = 'ok'; x.end = t;
          if (n) n.test = { ts: t, ok: true, id: x.id };
          audit('system', 'a_test_ok', { x: x.node });
          return;
        }
        x.steps[x.cur].status = 'run'; x.step_at = t + (wait || 0);
      }
      if (st.k === 'radio') {
        if (el < 1800) return;
        // a silent sensor does not answer: three tries, then the test stops here
        if (n.silent) { if (el < 6000) return; done(false, { tries: 3 }); return; }
        n.last = t; done(true, { rssi: n.rssi, hops: n.zone === 'Z1' || n.zone === 'Z2' ? 1 : 2, rt: 640 + (n.id.charCodeAt(2) * 37) % 500 });
      } else if (st.k === 'sensor') {
        if (el < 2200) return;
        done(true, { bat: n.battery, smoke: 'ok', cam: 'ok', ir: 'ok' });
      } else if (st.k === 'central') {
        if (el < 900) return;
        done(true, { rules: 'ok' });
      } else if (st.k === 'sms') {
        if (!x.sms) {
          x.sms = queue(1, 'test', 1, 'fr', 'PyroNet TEST ' + x.id + ': chaine ' + x.node + ' OK (radio, capteurs, noeud central, SMS). Aucune action.', { test: x.id }).id;
          return;
        }
        var m = byId(S.messages, x.sms);
        if (m && m.status === 'delivered') done(true, { s: Math.round((m.deliver_at - x.step_at) / 100) / 10 });
        else if (el > 45000) done(false, { status: m ? m.status : 'lost' });
      } else if (st.k === 'screen') {
        if (el < 600) return;
        done(true, { rt: el });
      }
    });
  }

  /* ---------- scenario steps (demo panel) ---------- */
  function suspect(nodeId, opt) {
    var n = byId(S.nodes, nodeId); if (!n) return;
    var exists = S.alerts.find(function (x) { return x.node === nodeId && x.status === 'pending'; });
    if (exists) return;
    var t = now(), cues = opt.cues, corr = cues.filter(function (c) { return c[0] !== 'cue_danger'; }).length >= 2;
    var score = fusion(opt.nodeScore, S.weather.fwi, corr);
    var al = { id: 'E' + (100 + seq++), node: nodeId, zone: n.zone, ts: t, level: 2, cues: cues,
      node_score: opt.nodeScore, fwi: S.weather.fwi, corroborated: corr, score: score,
      plume: opt.plume, fire: opt.fire || null, status: 'pending',
      thumbs: { cam: 'sim:cam:' + (opt.plume || 0), ir: 'sim:ir:' + (opt.heat || 0) },
      escalate_at: score >= HIGH_CONFIDENCE ? t + ESCALATE_AFTER_S * 1000 : null };
    S.alerts.unshift(al);
    n.level = 2; n.last = t;
    var burn = S.burns.find(function (b) { return b.status === 'approved' && b.node === nodeId && b.start <= t && b.end >= t; });
    if (burn) {
      al.status = 'planned_burn'; al.escalate_at = null; al.burn = burn.id;
      n.level = 1;
      audit('system', 'a_burn', { x: al.id });
      return;
    }
    setZone(n.zone, Math.max(2, (byId(S.zones, n.zone) || {}).level || 0));
    queue(2, 'rangers', 4, 'fr', 'PyroNet: NIVEAU 2 FUMÉE SUSPECTÉE, zone ' + zoneName(n.zone, 'fr') + ', capteur ' + nodeId +
      '. Vérification en cours sur Watchtower.', { ref: n.zone + ' · ' + nodeId });
    queueOwners(2, ownersNear(n), 'PyroNet: رُصد دخان قرب قطعتكم في ' + zoneName(n.zone, 'ar') + '. التحقق جارٍ.',
      'PyroNet: fumée détectée près de votre parcelle, zone ' + zoneName(n.zone, 'fr') + '. Vérification en cours.', { ref: n.zone + ' · ' + nodeId });
    if (opt.drone) launchDrone(al);
  }

  function launchDrone(al) {
    var n = byId(S.nodes, al.node);
    S.drone.status = 'flying'; S.drone.target = { x: n.x + 12, y: n.y - 10, alert: al.id, node: n.id };
  }
  function droneHome() { S.drone.status = 'returning'; S.drone.target = { x: S.central.x, y: S.central.y }; }

  /* ---------- satellite detections (NASA FIRMS) ----------
     The central node fetches them (tools/firms.py shows how) and merges each new one here:
     near a burning fire it confirms it, near a planned burn it is that burn, near a smoke alert it is
     one more cue, and anywhere else it becomes an alert for a person to check. A satellite pixel
     arrives hours after the pass, so a satellite-only alert never escalates on its own. */
  var BMAP = window.BASEMAP || { w: 1800, h: 1231, m_per_px: 9.5 };
  var SAT_NEAR = 1500 / BMAP.m_per_px;          // 1.5 km in map pixels
  var SAT_MAX_AGE = 24 * 3600e3;                // detections older than a day are dropped
  var SAT_SCORE = { high: 75, nominal: 55, low: 30 };
  function dist(a, b) { return Math.hypot(a.x - b.x, a.y - b.y); }
  function kmTxt(px) { return (px * BMAP.m_per_px / 1000).toFixed(1); }
  function hhmm(ts) { var d = new Date(ts); return ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2); }
  function inPoly(p, poly) {
    var inside = false;
    for (var i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      var a = poly[i], b = poly[j];
      if ((a[1] > p.y) !== (b[1] > p.y) && p.x < (b[0] - a[0]) * (p.y - a[1]) / (b[1] - a[1]) + a[0]) inside = !inside;
    }
    return inside;
  }
  function zoneAt(p) { var z = ZONES.filter(function (z) { return inPoly(p, z.poly); })[0]; return z ? z.id : null; }
  /* the sector a place belongs to, or the closest one when it lies just outside every outline */
  function zoneNear(p) {
    var z = zoneAt(p); if (z) return z;
    return ZONES.map(function (q) { return { id: q.id, d: polyDist(p, q.poly) }; }).sort(function (a, b) { return a.d - b.d; })[0].id;
  }
  function satCue(h) { return ['cue_sat_' + h.conf, { s: h.sat + ' (' + h.sensor + ')', t: hhmm(h.ts) }]; }

  function ingestHotspots(list, origin) {
    var t = now(), added = 0;
    (list || []).forEach(function (h) {
      if (!h || t - h.ts > SAT_MAX_AGE || S.hotspots.some(function (x) { return x.id === h.id; })) return;
      var p = h.x != null ? h : window.Router ? Router.fromLatLon(h.lat, h.lon) : null;
      if (!p || p.x < -50 || p.y < -50 || p.x > BMAP.w + 50 || p.y > BMAP.h + 50) return;  // outside the map
      var hs = {}; for (var k in h) hs[k] = h[k];
      hs.x = p.x; hs.y = p.y; hs.origin = origin; hs.link = null; hs.seen = t;
      S.hotspots.unshift(hs); added++;
      fuse(hs);
    });
    S.hotspots.sort(function (a, b) { return b.ts - a.ts; });
    return added;
  }
  function fuse(h) {
    var fires = S.fires.filter(function (f) { return f.status === 'active'; }).sort(function (a, b) { return dist(a, h) - dist(b, h); });
    if (fires[0] && dist(fires[0], h) <= SAT_NEAR * 1.5) {
      var f = fires[0]; h.link = { kind: 'fire', id: f.id }; f.sat = (f.sat || 0) + 1; f.sat_ts = Math.max(f.sat_ts || 0, h.ts);
      audit('system', 'a_sat_fire', { x: f.id });
      return;
    }
    var burn = S.burns.filter(function (b) {
      var n = byId(S.nodes, b.node); return n && b.status === 'approved' && b.start - 3600e3 <= h.ts && b.end + 3600e3 >= h.ts && dist(n, h) <= SAT_NEAR;
    })[0];
    if (burn) { h.link = { kind: 'burn', id: burn.id }; return; }
    var al = S.alerts.filter(function (a) {
      if (a.status !== 'pending') return false;
      var n = byId(S.nodes, a.node); return dist(a.x != null ? a : n, h) <= SAT_NEAR;
    })[0];
    if (al) {
      h.link = { kind: 'alert', id: al.id };
      al.cues.push(satCue(h));
      if (!al.corroborated) {
        al.corroborated = true; al.score = fusion(al.node_score, al.fwi, true);
        if (!al.escalate_at && !al.source && al.score >= HIGH_CONFIDENCE) al.escalate_at = now() + ESCALATE_AFTER_S * 1000;
      }
      audit('system', 'a_sat_cue', { x: al.id });
      return;
    }
    if (h.conf === 'low') return;  // shown on the map, not worth waking anyone
    var n2 = S.nodes.slice().sort(function (a, b) { return dist(a, h) - dist(b, h); })[0];
    var zone = zoneAt(h) || n2.zone;
    var a = { id: 'E' + (100 + seq++), node: n2.id, zone: zone, ts: now(), level: 2, source: 'sat', hotspot: h.id, x: h.x, y: h.y,
      cues: [satCue(h), ['cue_sat_only', { d: kmTxt(dist(n2, h)), n: n2.id }]],
      node_score: SAT_SCORE[h.conf], fwi: S.weather.fwi, corroborated: false, score: fusion(SAT_SCORE[h.conf], S.weather.fwi, false),
      status: 'pending', thumbs: { cam: '', ir: '' }, escalate_at: null };
    S.alerts.unshift(a);
    h.link = { kind: 'alert', id: a.id };
    n2.level = Math.max(n2.level, 2);
    setZone(zone, Math.max(2, (byId(S.zones, zone) || {}).level || 0));
    audit('system', 'a_sat_alert', { x: a.id });
    queue(2, 'rangers', 4, 'fr', 'PyroNet: NIVEAU 2 DÉTECTION SATELLITE (NASA FIRMS), zone ' + zoneName(zone, 'fr') + ', près de ' + n2.id +
      '. À vérifier sur Watchtower.', { ref: zone + ' · ' + n2.id });
  }

  /* real detections: written by tools/firms.py into data/firms.json, read when the page is served over http */
  function pollFirms() {
    if (!/^https?:$/.test(location.protocol) || !window.fetch) return;
    fetch('data/firms.json', { cache: 'no-store' }).then(function (r) {
      if (!r.ok) throw r.status;
      return r.json();
    }).then(function (d) {
      var stale = Date.now() - d.updated > 3 * 3600e3;
      S.firms = { status: d.status !== 'ok' ? 'error' : stale ? 'stale' : 'ok', origin: 'nasa', updated: d.updated,
        last_pass: d.last_pass || null, error: d.error || null };
      ingestHotspots(d.hotspots, 'nasa');
      changed();
    }, function (e) {
      if (S.firms.origin === 'demo') return;
      S.firms = { status: e === 404 ? 'off' : 'error', origin: null, updated: null, last_pass: null, error: e === 404 ? null : String(e) };
      changed();
    });
  }
  /* simulated detection, with the same fields as a real one */
  function toLatLon(x, y) {
    var P = window.ROADGRAPH && ROADGRAPH.proj; if (!P) return { lat: null, lon: null };
    var n = 256 * Math.pow(2, P.zoom), wx = x / P.scale + P.ox, wy = y / P.scale + P.oy;
    return { lat: Math.atan(Math.sinh(Math.PI * (1 - 2 * wy / n))) * 180 / Math.PI, lon: wx / n * 360 - 180 };
  }
  function synth(x, y, ts, sat, conf, frp) {
    var ll = toLatLon(x, y), viirs = sat !== 'Aqua' && sat !== 'Terra';
    return { id: 'sim-' + sat + '-' + ts + '-' + Math.round(x) + ',' + Math.round(y), lat: ll.lat, lon: ll.lon, x: x, y: y, ts: ts,
      sensor: viirs ? 'VIIRS' : 'MODIS', sat: sat, conf: conf, frp: frp, scan: viirs ? 0.41 : 1.1, track: viirs ? 0.37 : 1.0,
      dn: new Date(ts).getHours() >= 7 && new Date(ts).getHours() < 19 ? 'D' : 'N' };
  }

  var scenario = {
    n07: function () {
      suspect('N03', { nodeScore: 82, plume: 82, heat: 70, drone: true, fire: 'A',
        cues: [['cue_plume', { p: 82 }], ['cue_pm'], ['cue_neighbour', { n: 'N02' }], ['cue_danger']] });
    },
    weak: function () {
      suspect('N07', { nodeScore: 55, plume: 41, heat: 0, drone: false,
        cues: [['cue_pm'], ['cue_danger']] });
    },
    burn: function () {
      suspect('N04', { nodeScore: 70, plume: 64, heat: 40, drone: false,
        cues: [['cue_plume', { p: 64 }], ['cue_pm']] });
    },
    three: function () {
      // Three fires burn at once: A (grass, near Ouled Ali), C (scrub, above Bir Zitoun), B (pine, no homes).
      var made = [];
      ['A', 'C', 'B'].forEach(function (id0) {
        var cur = byId(S.fires, id0), id = id0;
        if (cur && cur.status === 'active') return;
        if (cur) { id = freeFireId(); FIRE_DEFS[id] = FIRE_DEFS[id0]; }
        {
          var d = FIRE_DEFS[id], al = { id: 'E' + (100 + seq++), node: d.node, zone: d.zone, ts: now(), level: 3,
            cues: [['cue_plume', { p: 90 }], ['cue_pm'], ['cue_drone']], node_score: 90, fwi: S.weather.fwi,
            corroborated: true, score: fusion(90, S.weather.fwi, true), plume: 90, fire: id, status: 'confirmed',
            by: 'system', done: now(), thumbs: { cam: 'sim:cam:90', ir: 'sim:ir:90' }, escalate_at: null };
          S.alerts.unshift(al);
          made.push(id);
          ownersFire(makeFire(id, al.id));
        }
      });
      S.alerts.forEach(function (a) { if (a.status === 'pending' && a.fire && byId(S.fires, a.fire)) { a.status = 'confirmed'; a.by = 'system'; } });
      if (made.length) audit('system', 'a_auto', { x: made.join(', ') });
      if (S.drone.status !== 'home') droneHome();
      queue(3, 'civil', 3, 'fr', civilText());
    },
    sat: function () {
      // The afternoon pass: NOAA-20 saw a hot spot north-east of the sensors, outside their coverage,
      // about two hours ago (NASA's near-real-time data arrives a few hours after the pass).
      var t = now(), list = [synth(1684, 334, t - 2 * 3600e3 - 7 * 60e3, 'NOAA-20', 'nominal', 6.8)];
      var a = byId(S.fires, 'A');
      if (a && a.status === 'active') list.push(synth(a.x + 6, a.y - 4, t - 95 * 60e3, 'Suomi NPP', 'high', 24.5));
      ingestHotspots(list, 'demo');
      if (S.firms.origin !== 'nasa') S.firms = { status: 'ok', origin: 'demo', updated: t, last_pass: list[list.length - 1].ts, error: null };
    },
    silent: function () {
      var n = byId(S.nodes, 'N05'); n.silent = true; n.last = now() - 18 * 60e3;
    },
    reset: function () { window.Demo.resetAccounts(); start(onChange); }
  };

  /* ---------- clock: heartbeats, drone, countdowns, SMS modem ---------- */
  function tick() {
    var t = now();
    S.updated = t;
    // satellite detections older than a day leave the map
    if (S.hotspots.length && t - S.hotspots[S.hotspots.length - 1].ts > SAT_MAX_AGE) S.hotspots = S.hotspots.filter(function (h) { return t - h.ts <= SAT_MAX_AGE; });
    // heartbeats
    S.nodes.forEach(function (n) { if (!n.silent && t - n.last > 30000) n.last = t - Math.floor(Math.random() * 3000); });
    sampleTelemetry(t);
    camClips(t);
    // the live reading, every 5 s: what the box measures now, before the next 30 s sample is stored
    S.nodes.forEach(function (n) {
      if (n.silent || t - (n.read_ts || 0) < 5000) return;
      n.read = lastRead(reading(n, t, heatAt(n, t))); n.read_ts = t;
    });
    // operator timer
    S.alerts.forEach(function (a) {
      if (a.status === 'pending' && a.escalate_at && t >= a.escalate_at) actions.confirm({ alert: a.id, auto: true }, 'system');
    });
    // drone
    var d = S.drone;
    if (d.target && (d.status === 'flying' || d.status === 'returning')) {
      var dx = d.target.x - d.x, dy = d.target.y - d.y, dist = Math.sqrt(dx * dx + dy * dy), step = 45;
      if (dist <= step) {
        d.x = d.target.x; d.y = d.target.y;
        if (d.status === 'flying') {
          d.status = 'hover';
          var al = byId(S.alerts, d.target.alert);
          if (al && al.status === 'pending') { al.cues.push(['cue_drone']); al.drone = 'flames'; }
        } else { d.status = 'home'; d.target = null; }
      } else { d.x += dx / dist * step; d.y += dy / dist * step; }
    }
    // confirmed-fire updates every 20 s
    if (S.next_update && t >= S.next_update) {
      burning().forEach(function (f) {
        f.growth = Math.min(1.6, f.growth + 0.04);
        f.spread = spread(f);
        if (f.arrival != null && f.arrival > 1) f.arrival -= 1;
      });
      S.held += burning().length; // nothing changed in level or direction: quiet rule, no repeat SMS
      S.next_update = t + UPDATE_EVERY_S * 1000;
    }
    modem(t);
    runTests(t);
    changed();
  }

  /* One message at a time through the modem, highest priority first. */
  var busy = null;
  function modem(t) {
    if (busy) {
      if (t < busy.until) return;
      var m = busy.m; busy = null;
      if (m.failFirst && !failOnce[m.id]) { failOnce[m.id] = true; m.status = 'failed'; m.retry_at = t + 5000; }
      else { m.status = 'sent'; m.sent = t; m.deliver_at = t + 2500; }
    }
    S.messages.forEach(function (m) {
      if (m.status === 'sent' && m.deliver_at && t >= m.deliver_at) m.status = 'delivered';
      if (m.status === 'failed' && t >= m.retry_at) m.status = 'queued';
    });
    var next = S.messages.filter(function (m) { return m.status === 'queued'; })
      .sort(function (a, b) { return b.prio - a.prio || a.ts - b.ts; })[0];
    if (next) { next.status = 'sending'; next.tries += 1; busy = { m: next, until: t + 1500 }; }
  }

  function start(cb) {
    timers.forEach(clearInterval); timers = []; busy = null; failOnce = {}; seq = 1;
    onChange = cb;
    S = initial();
    S.telemetry = telemetryInit(S.nodes, now());
    refreshAccounts();
    timers.push(setInterval(tick, 1000));
    pollFirms(); timers.push(setInterval(pollFirms, 60000));
    changed();
    return S;
  }

  /* ---------- what each role receives ----------
     The node sends each session only what its role needs, it does not just hide the rest on screen.
     A landowner gets their own parcels, requests, reports and messages, the fires and pending checks
     close to their land in a short form, and the sensors around it. The administrator gets the
     accounts and the land register, no operations. Response and technician get the operations,
     never the accounts. */
  var OWNER_SEE_PX = 6000 / BMAP.m_per_px;
  var ACC_ACTS = ['a_login', 'a_logout', 'a_locked', 'a_pass', 'a_user_new', 'a_user_edit', 'a_user_off', 'a_user_on', 'a_user_reset'];
  function pick(o, keys) { var r = {}; keys.forEach(function (k) { if (o[k] !== undefined) r[k] = o[k]; }); return r; }
  function base() {
    return { mode: S.mode, updated: S.updated, weather: S.weather, zones: S.zones, hamlets: S.hamlets, roads: S.roads, peaks: S.peaks,
      base: S.base, central: S.central, drone: { x: S.central.x, y: S.central.y, status: 'home', target: null }, siren: false,
      alerts: [], fires: [], hotspots: [], nodes: [], messages: [], resident: [], burns: [], reports: [], parcels: [], tests: [], audit: [],
      firms: { status: 'off' }, held: 0, next_update: null, users: [], accounts: [], telemetry: null, cameras: [] };
  }
  function ownerView(acc) {
    var v = base(), mine = S.parcels.filter(function (p) { return p.owner === acc.id; });
    function near(p, px) { return mine.some(function (q) { return polyDist(p, q.poly) <= px; }); }
    v.parcels = mine;
    v.users = [publicAccount(acc)];
    v.me = { phone: acc.phone || null, sms_lang: acc.sms_lang === 'fr' ? 'fr' : 'ar', max_contacts: MAX_CONTACTS,
      contacts: (acc.contacts || []).map(function (c) { return pick(c, ['id', 'name', 'phone', 'lang']); }) };
    // the sensors around their land, and the closest one to each parcel even when farther
    var ids = {};
    S.nodes.forEach(function (n) { if (near(n, OWNER_SEE_PX)) ids[n.id] = 1; });
    mine.forEach(function (q) { var c = polyCentre(q.poly); ids[S.nodes.slice().sort(function (a, b) { return polyDist(a, q.poly) - polyDist(b, q.poly) || dist(a, c) - dist(b, c); })[0].id] = 1; });
    v.nodes = S.nodes.filter(function (n) { return ids[n.id]; }).map(function (n) { return pick(n, ['id', 'zone', 'x', 'y', 'level', 'last', 'silent']); });
    v.fires = S.fires.filter(function (f) { return f.status === 'active' && near(f, OWNER_SEE_PX); })
      .map(function (f) { return pick(f, ['id', 'zone', 'x', 'y', 'status', 'phase', 'ts', 'spread']); });
    v.alerts = S.alerts.filter(function (a) { var n = a.x != null ? a : byId(S.nodes, a.node); return a.status === 'pending' && n && near(n, OWNER_NEAR_PX); })
      .map(function (a) { var n = a.x != null ? a : byId(S.nodes, a.node); return { id: a.id, zone: a.zone, ts: a.ts, status: a.status, x: n.x, y: n.y, node: a.node }; });
    v.burns = S.burns.filter(function (b) { return b.by === acc.id; }).map(function (b) { return pick(b, ['id', 'parcel', 'zone', 'node', 'by', 'ts', 'start', 'end', 'note', 'status', 'decided_at', 'reason', 'reason_code']); });
    v.reports = S.reports.filter(function (r) { return r.by === acc.id; }).map(function (r) {
      var al = byId(S.alerts, r.alert), o = pick(r, ['id', 'ts', 'kind', 'parcel', 'x', 'y', 'note']);
      o.status = !al ? 'closed' : al.status === 'pending' ? 'checking' : al.status === 'confirmed' ? 'confirmed' : al.status === 'planned_burn' ? 'burn' : 'rejected';
      o.done = al && al.done || null;
      return o;
    });
    v.messages = S.messages.filter(function (m) { return m.to === 'owner' && m.owners && m.owners.indexOf(acc.id) >= 0; })
      .map(function (m) { return pick(m, ['id', 'ts', 'prio', 'to', 'lang', 'text', 'status', 'direct']); });
    // the lookout camera when it covers their land; only the clips of what happened near them
    v.cameras = (S.cameras || []).filter(function (c) { return mine.some(function (q) { return polyDist(c, q.poly) * BMAP.m_per_px <= c.range_m; }); })
      .map(function (c) { var o = {}; for (var k in c) o[k] = c[k]; o.clips = c.clips.filter(function (k) { return near(k, OWNER_SEE_PX); }); return o; });
    return v;
  }
  function adminView(acc) {
    var v = base();
    refreshAccounts();
    v.parcels = S.parcels; v.users = S.users; v.accounts = S.accounts;
    // the accounts desk sees what happens to accounts, not the operations (separation of duties)
    v.audit = S.audit.filter(function (e) { return ACC_ACTS.indexOf(e.act) >= 0; }).slice(0, 200);
    return v;
  }
  function view(tk) {
    var x = sessions()[tk], acc = x && x.exp >= now() ? byId(ACCOUNTS, x.user) : null;
    if (!S || !acc || acc.disabled) return null;
    if (acc.role === 'owner') return ownerView(acc);
    if (acc.role === 'admin') return adminView(acc);
    var v = {}; for (var k in S) v[k] = S[k];
    v.accounts = [];
    // who signed in, when, and what happened to accounts is for the administrator only
    v.audit = S.audit.filter(function (e) { return ACC_ACTS.indexOf(e.act) < 0; });
    if (acc.role !== 'tech') v.telemetry = null;   // two hours of readings: only the technician's screen needs them
    return v;
  }

  window.Demo = {
    start: start,
    state: function () { return S; },
    view: view,
    /* returns false when the session or the role does not allow the action, else the action's answer */
    send: function (action, tk) {
      var user = allowed(tk, action.type), fn = actions[action.type] || accountActions[action.type] || ownerActions[action.type];
      if (!user || !fn) return false;
      var r = fn(action, user); changed(); return r || { ok: true };
    },
    login: login, resume: resume, logout: logout,
    /* demo only: put back the five demo accounts and parcel owners */
    resetAccounts: function () {
      localStorage.removeItem(ACC_KEY); localStorage.removeItem(ACC_KEY + '.parcels');
      ACCOUNTS = loadAccounts();
      PARCELS.forEach(function (p) { p.owner = p.id === 'P1' || p.id === 'P2' ? 'o1' : null; });
      if (S) { S.parcels.forEach(function (p) { p.owner = byId(PARCELS, p.id).owner; }); refreshAccounts(); changed(); }
    },
    run: function (step) { if (scenario[step]) { scenario[step](); changed(); } },
    steps: ['n07', 'weak', 'burn', 'three', 'sat', 'silent', 'reset'],
    smsInfo: smsInfo,
    SILENT_AFTER_S: SILENT_AFTER_S,
    ESCALATE_AFTER_S: ESCALATE_AFTER_S
  };
})();
