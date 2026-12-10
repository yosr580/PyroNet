import 'dart:math' as math;
import 'package:flutter/material.dart';
import '../i18n.dart';
import '../main.dart';
import '../store.dart';
import '../theme.dart';
import 'basemap.dart';

/// What the map points at: tapped, or asked for from a card ("Z2 · N07").
class MapSel {
  final String kind, id; // zone | node | fire | hamlet | cam
  const MapSel(this.kind, this.id);
  @override
  bool operator ==(Object other) => other is MapSel && other.kind == kind && other.id == id;
  @override
  int get hashCode => Object.hash(kind, id);
}

/// Asks the map to move: set by cards elsewhere in the app, read by the map.
class MapFocus extends ChangeNotifier {
  MapSel? sel;
  Offset? at;
  int n = 0;
  void go(MapSel s, Offset p) {
    sel = s;
    at = p;
    n++;
    notifyListeners();
  }
}

const silentAfterMs = 900 * 1000;
bool isSilent(Json n) => DateTime.now().millisecondsSinceEpoch - ((n['last'] ?? 0) as num) > silentAfterMs;

// The map keeps the dashboard's dark map tokens in both themes: it is a photograph of the ground.
final _night = Tok.night;
const _ground = Color(0xFF050605), _paper = Color(0xFFFFFAF0);

class MapView extends StatefulWidget {
  final MapFocus focus;
  final void Function(MapSel?) onSelect;
  final MapSel? sel;
  const MapView({super.key, required this.focus, required this.onSelect, this.sel});
  @override
  State<MapView> createState() => _MapViewState();
}

class _MapViewState extends State<MapView> with SingleTickerProviderStateMixin {
  final tc = TransformationController();
  late final AnimationController anim = AnimationController(vsync: this, duration: const Duration(milliseconds: 520));
  Animation<Matrix4>? moving;
  Size view = Size.zero;
  bool fitted = false;
  int focusN = 0;

  @override
  void initState() {
    super.initState();
    anim.addListener(() {
      if (moving != null) tc.value = moving!.value;
    });
    widget.focus.addListener(_onFocus);
  }

  @override
  void dispose() {
    widget.focus.removeListener(_onFocus);
    anim.dispose();
    tc.dispose();
    super.dispose();
  }

  double get minScale => view.isEmpty ? .2 : math.max(view.width / Basemap.w, view.height / Basemap.h);

  void _fit() {
    // open on the mountain: the zones fill the screen, the base station at the edge
    final s = minScale * 1.05;
    _set(const Offset(1050, 640), s, animate: false);
    fitted = true;
  }

  void _set(Offset p, double s, {bool animate = true}) {
    s = s.clamp(minScale, 4.0);
    var tx = view.width / 2 - p.dx * s, ty = view.height / 2 - p.dy * s;
    tx = tx.clamp(view.width - Basemap.w * s, 0.0);
    ty = ty.clamp(view.height - Basemap.h * s, 0.0);
    final m = Matrix4.identity()
      ..translate(tx, ty)
      ..scale(s);
    if (!animate || MediaQuery.of(context).disableAnimations) {
      tc.value = m;
      return;
    }
    moving = Matrix4Tween(begin: tc.value, end: m).animate(CurvedAnimation(parent: anim, curve: Curves.easeOutCubic));
    anim.forward(from: 0);
  }

  void _onFocus() {
    final f = widget.focus;
    if (f.n == focusN || f.at == null || view.isEmpty) return;
    focusN = f.n;
    _set(f.at!, math.max(tc.value.getMaxScaleOnAxis(), minScale * 2.2));
  }

  /// What is under a tap, in map pixels: fire, sensor, camera, village, then the zone around it.
  MapSel? hit(Store st, Offset p) {
    final k = 1 / tc.value.getMaxScaleOnAxis();
    final r = 22 * k;
    for (final f in st.list('fires')) {
      if (f['status'] != 'active') continue;
      final fx = (f['x'] as num).toDouble(), fy = (f['y'] as num).toDouble();
      if (Rect.fromLTRB(fx - 50 * k, fy - 46 * k, fx + 50 * k, fy + 4 * k).contains(p)) return MapSel('fire', f['id']);
    }
    MapSel? best;
    var bd = r;
    void near(String kind, Json o) {
      final d = (Offset((o['x'] as num).toDouble(), (o['y'] as num).toDouble()) - p).distance;
      if (d < bd) {
        bd = d;
        best = MapSel(kind, o['id'] as String);
      }
    }

    for (final n in st.list('nodes')) {
      near('node', n);
    }
    for (final c in st.list('cameras')) {
      near('cam', c);
    }
    for (final h in st.list('hamlets')) {
      near('hamlet', h);
    }
    if (best != null) return best;
    for (final z in st.list('zones')) {
      if (_poly(z['poly'] as List).contains(p)) return MapSel('zone', z['id']);
    }
    return null;
  }

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context);
    return LayoutBuilder(builder: (context, box) {
      final was = view;
      view = box.biggest;
      if (!fitted || was != view) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted) return;
          if (!fitted) {
            _fit();
          } else {
            _set(tc.toScene(view.center(Offset.zero)), tc.value.getMaxScaleOnAxis(), animate: false);
          }
          _onFocus();
        });
      }
      return ClipRect(
        child: ColoredBox(
          color: _night.deep,
          child: InteractiveViewer(
            transformationController: tc,
            constrained: false,
            minScale: minScale,
            maxScale: 4,
            boundaryMargin: EdgeInsets.zero,
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTapUp: (d) => widget.onSelect(hit(st, d.localPosition)),
              child: SizedBox(
                width: Basemap.w,
                height: Basemap.h,
                child: Stack(children: [
                  Positioned.fill(
                    child: ColorFiltered(
                      // the dashboard's satellite treatment: darker, less saturated, a touch more contrast
                      colorFilter: const ColorFilter.matrix([
                        .78, .06, .01, 0, -10,
                        .04, .76, .02, 0, -10,
                        .03, .05, .70, 0, -10,
                        0, 0, 0, 1, 0,
                      ]),
                      child: Image.asset('assets/map/bargou.jpg', fit: BoxFit.fill, filterQuality: FilterQuality.medium),
                    ),
                  ),
                  Positioned.fill(
                    child: RepaintBoundary(
                      child: CustomPaint(
                        painter: MapPainter(state: st.state ?? const {}, tc: tc, sel: widget.sel, lang: st.lang),
                      ),
                    ),
                  ),
                ]),
              ),
            ),
          ),
        ),
      );
    });
  }
}

Path _poly(List pts) {
  final p = Path();
  for (var i = 0; i < pts.length; i++) {
    final x = (pts[i][0] as num).toDouble(), y = (pts[i][1] as num).toDouble();
    i == 0 ? p.moveTo(x, y) : p.lineTo(x, y);
  }
  return p..close();
}

Offset centroid(List pts) {
  var x = 0.0, y = 0.0;
  for (final q in pts) {
    x += (q[0] as num).toDouble();
    y += (q[1] as num).toDouble();
  }
  return Offset(x / pts.length, y / pts.length);
}

/// The whole overlay in map pixels. k = one screen pixel in map pixels, so lines and labels keep their size
/// while the photograph zooms.
class MapPainter extends CustomPainter {
  final Map<String, dynamic> state;
  final TransformationController tc;
  final MapSel? sel;
  final String lang;
  MapPainter({required this.state, required this.tc, required this.sel, required this.lang}) : super(repaint: tc);

  List<Json> L(String k) => ((state[k] as List?) ?? const []).cast<Json>();
  double d(Object? v) => (v as num).toDouble();

  @override
  void paint(Canvas canvas, Size size) {
    final s = tc.value.getMaxScaleOnAxis();
    final k = 1 / s;
    final tk = _night;
    final lc = [tk.calm, tk.watch, tk.susp, tk.fire];
    final stroke = Paint()
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;

    // roads: dark casing under the main ones, then the lines
    const rw = {1: 3.2, 2: 2.6, 3: 2.1, 4: 1.4, 5: 1.1};
    const rc = {1: Color(0xFFF0D49A), 2: Color(0xFFEDE2C8), 3: Color(0xE0E9E1CF), 4: Color(0x85E9E1CF), 5: Color(0x61E9E1CF)};
    for (final r in Basemap.roads) {
      if (r.c <= 3) {
        canvas.drawPath(r.path, stroke..color = _ground.withOpacity(.55)..strokeWidth = (rw[r.c]! + 2.4) * k);
      }
    }
    for (final r in Basemap.roads) {
      canvas.drawPath(r.path, stroke..color = rc[r.c]!..strokeWidth = rw[r.c]! * k);
    }

    // zones: dashed outline when calm, filled when something is happening
    for (final z in L('zones')) {
      final lvl = (z['level'] ?? 0) as int, hot = lvl >= 2, on = sel?.kind == 'zone' && sel?.id == z['id'];
      final p = _poly(z['poly'] as List), c = lc[lvl.clamp(0, 3)];
      final fo = lvl == 3 ? .28 : hot ? .2 : on ? .08 : 0.0;
      if (fo > 0) canvas.drawPath(p, Paint()..color = c.withOpacity(fo));
      canvas.drawPath(p, stroke..color = _ground.withOpacity(.55)..strokeWidth = (hot || on ? 4.5 : 3) * k);
      final line = stroke
        ..color = on ? Colors.white : c.withOpacity(hot || on ? 1 : .75)
        ..strokeWidth = (on ? 3 : hot ? 2.4 : 1.4) * k;
      hot || on ? canvas.drawPath(p, line) : _dashed(canvas, p, line, 6 * k, 4 * k);
    }

    // spread forecast: 30 and 60 minute fronts, with their uncertainty band
    for (final f in L('fires')) {
      if (f['status'] != 'active') continue;
      for (final e in ((f['spread'] as List?) ?? const []).reversed) {
        final m = (e['min'] as num).toInt(), unc = d(e['unc']), rx = d(e['rx']), ry = d(e['ry']);
        canvas.save();
        canvas.translate(d(e['cx']), d(e['cy']));
        canvas.rotate(d(e['rot']) * math.pi / 180);
        final band = Path()
          ..fillType = PathFillType.evenOdd
          ..addOval(Rect.fromCenter(center: Offset.zero, width: 2 * rx * (1 + unc), height: 2 * ry * (1 + unc)))
          ..addOval(Rect.fromCenter(center: Offset.zero, width: 2 * rx * (1 - unc), height: 2 * ry * (1 - unc)));
        canvas.drawPath(band, Paint()..color = const Color(0xFFFF5A4E).withOpacity(m == 30 ? .32 : .18));
        final ov = Path()..addOval(Rect.fromCenter(center: Offset.zero, width: 2 * rx, height: 2 * ry));
        canvas.drawPath(ov, stroke..color = _ground.withOpacity(.6)..strokeWidth = 4 * k);
        final front = stroke
          ..color = const Color(0xFFFFB3AD)
          ..strokeWidth = 2 * k;
        m == 60 ? _dashed(canvas, ov, front, 7 * k, 5 * k) : canvas.drawPath(ov, front);
        canvas.restore();
        final th = (d(e['rot']) + 90) * math.pi / 180;
        _label(canvas, t('t$m'), Offset(d(e['cx']) + math.sin(th) * rx * 1.02, d(e['cy']) - math.cos(th) * rx * 1.02), 11 * k,
            const Color(0xFFFFCFC4), center: true, weight: FontWeight.w500);
      }
    }

    // zone names
    for (final z in L('zones')) {
      final c = centroid(z['poly'] as List);
      _label(canvas, '${z['id']}  ${nm(z['name'])}', c, 11 * k, tk.ink.withOpacity(.9), center: true, weight: FontWeight.w500);
    }

    // peaks
    for (final p in L('peaks')) {
      final q = 5 * k, x = d(p['x']), y = d(p['y']);
      final tri = Path()..moveTo(x, y - q)..lineTo(x + q, y + q * .7)..lineTo(x - q, y + q * .7)..close();
      canvas.drawPath(tri, Paint()..color = _paper);
      canvas.drawPath(tri, stroke..color = _ground..strokeWidth = k);
    }

    // villages
    for (final h in L('hamlets')) {
      final q = (h['town'] == true ? 6 : 4.5) * k, o = Offset(d(h['x']), d(h['y']));
      final on = sel?.kind == 'hamlet' && sel?.id == h['id'];
      canvas.drawCircle(o, q, Paint()..color = on ? tk.watch : _paper);
      canvas.drawCircle(o, q, stroke..color = _ground..strokeWidth = 2 * k);
      _label(canvas, nm(h['name']), o.translate(0, -q - 13 * k), (h['town'] == true ? 14 : 12) * k, _paper,
          center: true, weight: FontWeight.w600);
    }

    // base station
    final base = state['base'];
    if (base is Map) {
      final o = Offset(d(base['x']), d(base['y'])), q = 6 * k;
      canvas.drawRect(Rect.fromCenter(center: o, width: 2 * q, height: 2 * q), Paint()..color = tk.cool);
      canvas.drawRect(Rect.fromCenter(center: o, width: 2 * q, height: 2 * q), stroke..color = _ground..strokeWidth = 2 * k);
    }

    // central node
    final c0 = state['central'];
    if (c0 is Map) {
      final x = d(c0['x']), y = d(c0['y']), cs = 9 * k;
      final tri = Path()..moveTo(x, y - cs * 1.4)..lineTo(x + cs, y + cs)..lineTo(x - cs, y + cs)..close();
      canvas.drawPath(tri, Paint()..color = const Color(0xFFEEF0F5));
      canvas.drawPath(tri, stroke..color = const Color(0xFF05070B)..strokeWidth = 2 * k);
    }

    // lookout camera: faint field of view, the mast, the lens
    for (final cm in L('cameras')) {
      final o = Offset(d(cm['x']), d(cm['y'])), R = d(cm['range_m']) / Basemap.mPerPx;
      final a1 = (d(cm['dir']) - d(cm['fov']) / 2) * math.pi / 180, a2 = (d(cm['dir']) + d(cm['fov']) / 2) * math.pi / 180;
      final on = sel?.kind == 'cam' && sel?.id == cm['id'];
      final fov = Path()
        ..moveTo(o.dx, o.dy)
        ..arcTo(Rect.fromCircle(center: o, radius: R), a1 - math.pi / 2, a2 - a1, false)
        ..close();
      canvas.drawPath(fov, Paint()..color = tk.cool.withOpacity(on ? .14 : .07));
      _dashed(canvas, fov, stroke..color = tk.cool.withOpacity(on ? .9 : .5)..strokeWidth = 1.5 * k, 6 * k, 5 * k);
      final q = 8 * k;
      final body = RRect.fromRectAndRadius(Rect.fromCenter(center: o, width: 2 * q, height: 1.5 * q), Radius.circular(2 * k));
      canvas.drawRRect(body, Paint()..color = on ? Colors.white : const Color(0xFFDCE6EC));
      canvas.drawRRect(body, stroke..color = _ground..strokeWidth = 2 * k);
      final online = cm['sim'] == true || cm['online'] == true;
      final rec = ((cm['clips'] as List?) ?? const []).any((x) => x['to'] == null || d(x['to']) > DateTime.now().millisecondsSinceEpoch);
      canvas.drawCircle(o, 2.5 * k, Paint()..color = rec ? tk.fire : online ? tk.calm : tk.ink3);
    }

    // sensors: halo when something is happening, dashed when silent
    for (final n in L('nodes')) {
      final o = Offset(d(n['x']), d(n['y'])), r = 7 * k, quiet = isSilent(n), lvl = ((n['level'] ?? 0) as int).clamp(0, 3);
      final col = quiet ? const Color(0xFF6B7682) : lc[lvl];
      if (!quiet && lvl >= 2) canvas.drawCircle(o, r * 2.3, Paint()..color = col.withOpacity(.35));
      if (sel?.kind == 'node' && sel?.id == n['id']) canvas.drawCircle(o, r * 2, stroke..color = Colors.white..strokeWidth = 2 * k);
      canvas.drawCircle(o, r, Paint()..color = col);
      canvas.drawCircle(o, r, stroke..color = const Color(0xFF05070B)..strokeWidth = 2 * k);
      _label(canvas, n['id'] as String, o.translate(r * 1.5, -r * 2), 10 * k, tk.ink, family: mono, weight: FontWeight.w500);
    }

    // fires: a tag with the priority on a stem pointing at the spot
    for (final f in L('fires')) {
      if (f['status'] != 'active') continue;
      final o = Offset(d(f['x']), d(f['y'])), on = sel?.kind == 'fire' && sel?.id == f['id'];
      final held = f['phase'] == 'contained';
      final label = t('fire_n', {'id': f['id']});
      final tp = _tp(label, 12 * k, Colors.white, FontWeight.w600, 'Plex');
      final H = 26 * k, stem = 12 * k, rb = 9 * k, W = tp.width + 20 * k + rb * 2 + 6 * k;
      final body = RRect.fromRectAndRadius(Rect.fromLTWH(o.dx - W / 2, o.dy - stem - H, W, H), Radius.circular(6 * k));
      final fill = held ? const Color(0xFF8A4A3C) : tk.fireFill;
      canvas.drawLine(o, o.translate(0, -stem), stroke..color = _ground..strokeWidth = 4 * k);
      canvas.drawLine(o, o.translate(0, -stem), stroke..color = fill..strokeWidth = 2 * k);
      canvas.drawCircle(o, 3.5 * k, Paint()..color = fill);
      canvas.drawCircle(o, 3.5 * k, stroke..color = _ground..strokeWidth = 1.5 * k);
      canvas.drawRRect(body.inflate(1.5 * k), Paint()..color = on ? Colors.white : _ground.withOpacity(.7));
      canvas.drawRRect(body, Paint()..color = fill);
      final cy = body.center.dy;
      tp.paint(canvas, Offset(body.left + 10 * k, cy - tp.height / 2));
      final rk = f['rank'];
      if (rk != null) {
        final rc0 = Offset(body.right - rb - 6 * k, cy);
        canvas.drawCircle(rc0, rb, Paint()..color = Colors.white);
        final rt = _tp('$rk', 11 * k, fill, FontWeight.w600, mono);
        rt.paint(canvas, rc0 - Offset(rt.width / 2, rt.height / 2));
      }
    }

    // drone, when out
    final dr = state['drone'];
    if (dr is Map && dr['status'] != 'home') {
      final o = Offset(d(dr['x']), d(dr['y'])), a = 7 * k;
      final w = stroke
        ..color = const Color(0xFFEEF0F5)
        ..strokeWidth = 2.8 * k;
      canvas.drawLine(o.translate(-a, -a), o.translate(a, a), w);
      canvas.drawLine(o.translate(a, -a), o.translate(-a, a), w);
      for (final q in [Offset(-a, -a), Offset(a, a), Offset(a, -a), Offset(-a, a)]) {
        canvas.drawCircle(o + q, a * .55, Paint()..color = const Color(0xFF05070B));
        canvas.drawCircle(o + q, a * .55, stroke..color = const Color(0xFFEEF0F5)..strokeWidth = 2 * k);
      }
    }
  }

  TextPainter _tp(String s, double fs, Color c, FontWeight w, String family, {Paint? fg}) {
    final fam = family == mono ? mono : (lang == 'ar' ? 'PlexArabic' : 'Plex');
    return TextPainter(
      text: TextSpan(text: s, style: TextStyle(fontSize: fs, color: fg == null ? c : null, foreground: fg, fontWeight: w, fontFamily: fam, height: 1.1)),
      textDirection: lang == 'ar' ? TextDirection.rtl : TextDirection.ltr,
    )..layout();
  }

  /// A label with a halo in the ground colour, so it reads over any pixel of the photograph.
  void _label(Canvas c, String s, Offset at, double fs, Color col, {bool center = false, FontWeight weight = FontWeight.w400, String family = 'Plex'}) {
    final halo = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = fs * .3
      ..strokeJoin = StrokeJoin.round
      ..color = const Color(0xE0070807);
    final a = _tp(s, fs, col, weight, family, fg: halo), b = _tp(s, fs, col, weight, family);
    final o = center ? at - Offset(b.width / 2, b.height / 2) : at;
    a.paint(c, o);
    b.paint(c, o);
  }

  void _dashed(Canvas c, Path p, Paint paint, double on, double off) {
    for (final m in p.computeMetrics()) {
      var x = 0.0;
      while (x < m.length) {
        c.drawPath(m.extractPath(x, math.min(x + on, m.length)), paint);
        x += on + off;
      }
    }
  }

  @override
  bool shouldRepaint(MapPainter oldDelegate) => true;
}

/// The legend: what the four colours mean.
class MapLegend extends StatelessWidget {
  const MapLegend({super.key});
  @override
  Widget build(BuildContext context) {
    final k = Tok.night;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(color: const Color(0xE60D0F0E), borderRadius: BorderRadius.circular(10), border: Border.all(color: k.line2)),
      child: Wrap(spacing: 12, runSpacing: 4, children: [
        for (var l = 0; l <= 3; l++)
          Row(mainAxisSize: MainAxisSize.min, children: [
            Container(width: 8, height: 8, decoration: BoxDecoration(color: k.level(l), shape: BoxShape.circle)),
            const SizedBox(width: 6),
            Text(t('lvl$l'), style: TextStyle(fontSize: 12, color: k.ink2)),
          ]),
      ]),
    );
  }
}
