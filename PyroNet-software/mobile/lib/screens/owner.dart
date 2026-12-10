import 'dart:math' as math;
import 'package:flutter/material.dart';
import '../i18n.dart';
import '../main.dart';
import '../store.dart';
import '../theme.dart';
import '../widgets.dart';
import 'alerts.dart' show userName;
import 'basemap.dart';
import 'camera.dart' show openCam, dm;
import 'fires.dart' show activeFires;
import 'map_view.dart' show isSilent;

/// A landowner sees their parcels, the fires near them, and asks to burn or reports smoke.
const nearKm = 6.0;
double _d(Object? v) => (v as num).toDouble();

bool inPoly(Map p, List poly) {
  var inside = false;
  final x = _d(p['x']), y = _d(p['y']);
  for (var i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    final a = poly[i], b = poly[j];
    if ((_d(a[1]) > y) != (_d(b[1]) > y) && x < (_d(b[0]) - _d(a[0])) * (y - _d(a[1])) / (_d(b[1]) - _d(a[1])) + _d(a[0])) inside = !inside;
  }
  return inside;
}

/// km from a point to a parcel's edge, 0 inside.
double polyKm(Map p, List poly) {
  if (inPoly(p, poly)) return 0;
  var best = double.infinity;
  final x = _d(p['x']), y = _d(p['y']);
  for (var i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    final ax = _d(poly[j][0]), ay = _d(poly[j][1]), dx = _d(poly[i][0]) - ax, dy = _d(poly[i][1]) - ay;
    final u = (((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)).clamp(0.0, 1.0);
    best = math.min(best, math.sqrt(math.pow(x - ax - u * dx, 2) + math.pow(y - ay - u * dy, 2)));
  }
  return best * Basemap.mPerPx / 1000;
}

Map<String, double> polyCentre(List poly) {
  var x = 0.0, y = 0.0;
  for (final p in poly) {
    x += _d(p[0]);
    y += _d(p[1]);
  }
  return {'x': x / poly.length, 'y': y / poly.length};
}

double bearing(Map a, Map b) => (math.atan2(_d(b['x']) - _d(a['x']), -(_d(b['y']) - _d(a['y']))) * 180 / math.pi + 360) % 360;
String km(double d) => I18n.num1(d.toStringAsFixed(1));
String fmtHa(Object? h) => I18n.num1(h);

List<Json> myParcels(Store st) => st.list('parcels').where((p) => p['owner'] == st.user?['id']).toList();

/// A fire within 6 km, a smoke alert within 3 km, else the parcel's sector level.
int parcelLevel(Store st, Json q) {
  var l = ((st.byId('zones', q['zone'])?['level']) ?? 0) as int;
  for (final a in st.list('alerts')) {
    if (a['status'] != 'pending') continue;
    final n = a['x'] != null ? a : st.byId('nodes', a['node']);
    if (n != null && polyKm(n, q['poly'] as List) <= 3) l = math.max(l, 2);
  }
  for (final f in activeFires(st)) {
    if (polyKm(f, q['poly'] as List) <= nearKm) l = 3;
  }
  return l;
}

class OwnerPage extends StatefulWidget {
  const OwnerPage({super.key});
  @override
  State<OwnerPage> createState() => _OwnerPageState();
}

class _OwnerPageState extends State<OwnerPage> {
  String? armed;

  void arm(String key) {
    setState(() => armed = key);
    Future.delayed(const Duration(seconds: 5), () {
      if (mounted && armed == key) setState(() => armed = null);
    });
  }

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok, tt = Theme.of(context).textTheme;
    final mine = myParcels(st);
    final w = (st.state?['weather'] as Map?) ?? const {};
    final fires = <({Json f, double d, Json? p})>[];
    for (final f in activeFires(st)) {
      var best = double.infinity;
      Json? bp;
      for (final q in mine) {
        final d = polyKm(f, q['poly'] as List);
        if (d < best) {
          best = d;
          bp = q;
        }
      }
      fires.add((f: f, d: best, p: bp));
    }
    fires.sort((a, b) => a.d.compareTo(b.d));
    final nearFires = fires.where((x) => x.d <= nearKm).toList();
    final near = nearFires.isNotEmpty ? nearFires.first : null;
    var lvl = 0;
    for (final q in mine) {
      lvl = math.max(lvl, parcelLevel(st, q));
    }
    final title = mine.length == 1 ? nm(mine.first['name']) : mine.isNotEmpty ? t('ow_parcels_n', {'n': mine.length}) : t('ow_land');

    return ListView(padding: const EdgeInsets.fromLTRB(16, 12, 16, 24), children: [
      // where things stand, in one card
      Panel(
        edge: k.level(lvl),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            Icon(Icons.home_outlined, size: 16, color: k.ink3),
            const SizedBox(width: 6),
            Text(t('ow_land'), style: TextStyle(fontSize: 12, color: k.ink3)),
            const Spacer(),
            LevelTag(lvl),
          ]),
          const SizedBox(height: 8),
          Text(title, style: tt.titleLarge),
          const SizedBox(height: 8),
          if (mine.isNotEmpty) ...[
            Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Icon(near != null ? Icons.local_fire_department_outlined : Icons.check_circle_outline_rounded, size: 18, color: near != null ? k.fire : k.calm),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  near != null ? t('ow_fire_p', {'id': near.f['id'], 'd': km(near.d), 'p': nm(near.p?['name'])}) : t('ow_ok'),
                  style: TextStyle(fontWeight: FontWeight.w500, color: near != null ? k.fireInk : k.ink),
                ),
              ),
            ]),
            const SizedBox(height: 4),
            Text(near != null ? t('ow_adv3') : t('ow_adv0', {'d': t('dg${w['danger'] ?? 0}')}), style: TextStyle(fontSize: 13, color: k.ink2)),
          ] else
            Text(t('ow_no_parcel'), style: TextStyle(color: k.ink2)),
          const SizedBox(height: 12),
          Wrap(spacing: 8, runSpacing: 8, children: [
            _Chip(Icons.air_rounded, t('wind_txt', {'s': w['wind_kmh'], 'd': I18n.dir(_d(w['wind_to'] ?? 0))})),
            _Chip(Icons.local_fire_department_outlined, '${t('danger')}${t('colon')}${t('dg${w['danger'] ?? 0}')}'),
          ]),
          if (mine.isNotEmpty) ...[
            const SizedBox(height: 12),
            ClipRRect(
              borderRadius: BorderRadius.circular(10),
              child: ParcelMap(parcels: mine, fires: [for (final x in nearFires) x.f], aspect: 16 / 10, labels: true),
            ),
          ],
          const SizedBox(height: 16),
          FilledButton.icon(
            style: FilledButton.styleFrom(backgroundColor: k.fireFill, foregroundColor: Colors.white),
            onPressed: () => showForm(context, const ReportForm()),
            icon: const Icon(Icons.warning_amber_rounded, size: 20),
            label: Text(t('rp_btn')),
          ),
          if (mine.isNotEmpty) ...[
            const SizedBox(height: 8),
            OutlinedButton.icon(
              onPressed: () => showForm(context, const BurnForm()),
              icon: const Icon(Icons.local_fire_department_outlined, size: 20),
              label: Text(t('bn_btn')),
            ),
          ],
          const SizedBox(height: 12),
          Row(children: [
            Icon(Icons.call_outlined, size: 16, color: k.ink3),
            const SizedBox(width: 8),
            Expanded(child: Text(t('ow_198'), style: TextStyle(fontSize: 13, color: k.ink2))),
          ]),
        ]),
      ),
      // the lookout camera, when it covers their land
      for (final cm in st.list('cameras')) ...[
        const SizedBox(height: 12),
        Panel(
          child: Row(children: [
            Icon(Icons.videocam_outlined, color: k.ink2),
            const SizedBox(width: 12),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(nm(cm['name']), style: tt.titleMedium),
                Text(t('cam_ow_sub', {'h': cm['keep_h']}), style: TextStyle(fontSize: 12, color: k.ink3)),
              ]),
            ),
            const SizedBox(width: 8),
            FilledButton(onPressed: () => openCam(context, cm['id'] as String), child: Text(t('cam_watch'))),
          ]),
        ),
      ],
      if (mine.isNotEmpty) ...[
        const SizedBox(height: 16),
        SectionHead(t('ow_parcels'), trailing: '${mine.length}'),
        for (final q in mine) ...[_ParcelCard(q, fires: [for (final x in fires) x.f]), const SizedBox(height: 8)],
      ],
      const SizedBox(height: 16),
      SectionHead(t('ow_fires')),
      if (fires.isEmpty || mine.isEmpty)
        Empty(Icons.check_circle_outline_rounded, t('ow_none'))
      else
        _Rows([
          for (final x in fires)
            _Row(
              icon: Icons.local_fire_department_outlined,
              hot: x.d <= nearKm && x.f['phase'] != 'contained',
              title: '${t('fire_n', {'id': x.f['id']})}${x.f['phase'] == 'contained' ? ' · ${t('fx_contained')}' : ''}',
              sub: [t('ow_where_p', {'d': km(x.d), 'dir': I18n.dir(bearing(polyCentre(x.p!['poly'] as List), x.f)), 'p': nm(x.p!['name'])})],
            ),
        ]),
      const SizedBox(height: 16),
      SectionHead(t('ow_burns')),
      _burns(st),
      const SizedBox(height: 16),
      SectionHead(t('ow_reports')),
      _reports(st),
      const SizedBox(height: 16),
      _recipients(st),
      const SizedBox(height: 16),
      SectionHead(t('ow_msgs')),
      () {
        final msgs = st.list('messages').where((m) => m['to'] == 'owner').toList();
        if (msgs.isEmpty) return Empty(Icons.sms_outlined, t('ow_no_msgs'));
        return _Rows([
          for (final m in msgs)
            _Row(
              icon: Icons.sms_outlined,
              title: m['text'] as String,
              titleDir: m['lang'] == 'ar' ? TextDirection.rtl : TextDirection.ltr,
              sub: ['${hm(m['ts'] as num)} · ${t(m['direct'] == true ? 'ow_msg_you' : 'ow_msg_all')} · ${t('st_${m['status']}')}'],
            ),
        ]);
      }(),
    ]);
  }

  String burnState(Json b) {
    final now = DateTime.now().millisecondsSinceEpoch;
    if (b['status'] == 'approved') return now < (b['start'] as num) ? 'next' : now > (b['end'] as num) ? 'done' : 'now';
    return b['status'] as String;
  }

  Widget _burns(Store st) {
    final burns = st.list('burns');
    if (burns.isEmpty) return Empty(Icons.local_fire_department_outlined, t('ow_no_burns'));
    final k = context.tok;
    return _Rows([
      for (final b in burns)
        () {
          final s = burnState(b), bp = st.byId('parcels', b['parcel']);
          final open = (b['status'] == 'declared' || b['status'] == 'approved') && (b['end'] as num) > DateTime.now().millisecondsSinceEpoch;
          final on = armed == 'bc:${b['id']}';
          return _Row(
            icon: Icons.local_fire_department_outlined,
            hot: s == 'now',
            title: bp != null ? nm(bp['name']) : '${b['zone']} · ${b['node']}',
            sub: [
              '${burnWhen(b)} · ${b['node']}',
              if (b['status'] == 'refused') t('bn_reason', {'r': burnReason(b)}),
              if ((b['note'] ?? '') != '') b['note'] as String,
            ],
            pill: t('ow_burn_$s'),
            pillColor: s == 'now' ? k.fire : s == 'next' ? k.calm : s == 'refused' ? k.fireInk : s == 'declared' ? k.watch : k.ink3,
            action: open
                ? _Small(on ? t('bn_cancel_sure') : t('bn_cancel'), danger: on, onTap: () {
                    if (!on) return arm('bc:${b['id']}');
                    setState(() => armed = null);
                    st.request({'type': 'burn_cancel', 'burn': b['id']}, (r) {
                      if (context.mounted) toast(context, r['ok'] == true ? t('bn_cancelled') : t('fe_${r['error'] ?? 'denied'}'));
                    });
                  })
                : null,
          );
        }(),
    ]);
  }

  Widget _reports(Store st) {
    final list = st.list('reports');
    if (list.isEmpty) return Empty(Icons.visibility_outlined, t('ow_no_reports'));
    final k = context.tok;
    return _Rows([
      for (final r in list)
        _Row(
          icon: Icons.visibility_outlined,
          hot: r['status'] == 'confirmed',
          title: t('rp_row_${r['kind']}', {'t': hm(r['ts'] as num)}),
          sub: [
            r['parcel'] != null ? nm(st.byId('parcels', r['parcel'])?['name']) : t('rp_from_gps'),
            if ((r['note'] ?? '') != '') r['note'] as String,
          ],
          pill: t('rps_${r['status']}'),
          pillColor: r['status'] == 'confirmed' ? k.fire : r['status'] == 'checking' ? k.watch : k.ink3,
        ),
    ]);
  }

  Widget _recipients(Store st) {
    final k = context.tok;
    final me = (st.state?['me'] as Map?) ?? const {'contacts': [], 'max_contacts': 5};
    final list = ((me['contacts'] as List?) ?? const []).cast<Map>();
    final max = (me['max_contacts'] ?? 5) as int;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Row(children: [
        Expanded(child: SectionHead(t('ow_rcpt'))),
        if (list.length < max)
          TextButton.icon(onPressed: () => showForm(context, const ContactForm()), icon: const Icon(Icons.add_rounded, size: 18), label: Text(t('ct_add'))),
      ]),
      Padding(padding: const EdgeInsets.fromLTRB(4, 0, 4, 8), child: Text(t('ow_rcpt_sub'), style: TextStyle(fontSize: 13, color: k.ink2))),
      _Rows([
        _Row(
          icon: Icons.phone_outlined,
          title: t('ow_you'),
          sub: [me['phone'] != null ? fmtPhone(me['phone'] as String) : t('ow_no_phone')],
          subMono: true,
          pill: langName[me['sms_lang']] ?? '',
          action: _Small(t('ow_edit'), onTap: () => showForm(context, const MeForm())),
        ),
        for (final c in list)
          () {
            final on = armed == 'ct:${c['id']}';
            return _Row(
              icon: Icons.people_outline_rounded,
              title: c['name'] as String,
              sub: [fmtPhone(c['phone'] as String)],
              subMono: true,
              pill: langName[c['lang']] ?? '',
              action: _Small(on ? t('ct_sure') : t('ct_remove'), danger: on, onTap: () {
                if (!on) return arm('ct:${c['id']}');
                setState(() => armed = null);
                st.request({'type': 'contact_remove', 'contact': c['id']});
              }),
            );
          }(),
      ]),
      if (list.length >= max) Padding(padding: const EdgeInsets.all(4), child: Text(t('ct_max', {'n': max}), style: TextStyle(fontSize: 12, color: k.ink3))),
    ]);
  }
}

const langName = {'ar': 'العربية', 'fr': 'Français'};

/// +21698123456 -> +216 98 123 456, easier to read back over the phone.
String fmtPhone(String p) {
  final m = RegExp(r'^\+216(\d{2})(\d{3})(\d{3})$').firstMatch(p);
  return m == null ? p : '+216 ${m[1]} ${m[2]} ${m[3]}';
}

String burnWhen(Json b) => t('bn_when', {'d': dm(b['start'] as num), 'a': hm(b['start'] as num), 'b': hm(b['end'] as num)});
String burnReason(Json b) => b['reason_code'] != null ? t('bn_why_${b['reason_code']}') : (b['reason'] ?? '') as String;

class _Chip extends StatelessWidget {
  final IconData icon;
  final String text;
  const _Chip(this.icon, this.text);
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(color: k.bg2, borderRadius: BorderRadius.circular(8), border: Border.all(color: k.line)),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Icon(icon, size: 14, color: k.ink3),
        const SizedBox(width: 6),
        Flexible(child: Text(text, style: TextStyle(fontSize: 12, color: k.ink2))),
      ]),
    );
  }
}

class _ParcelCard extends StatelessWidget {
  final Json q;
  final List<Json> fires;
  const _ParcelCard(this.q, {required this.fires});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final z = st.byId('zones', q['zone']), pl = parcelLevel(st, q), c = polyCentre(q['poly'] as List);
    final poly = q['poly'] as List;
    final sensors = [for (final n in st.list('nodes')) (n: n, d: polyKm(n, poly))]..sort((a, b) => a.d.compareTo(b.d));
    final sensor = sensors.isNotEmpty ? sensors.first : null;
    final pf = [for (final f in fires) if (polyKm(f, poly) <= nearKm) (f: f, d: polyKm(f, poly))];
    Widget kv(String a, String b) => Padding(
          padding: const EdgeInsets.only(top: 4),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            SizedBox(width: 110, child: Text(a, style: TextStyle(fontSize: 12, color: k.ink3))),
            Expanded(child: Text(b, style: const TextStyle(fontSize: 13))),
          ]),
        );
    return Panel(
      padding: EdgeInsets.zero,
      edge: k.level(pl),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        ParcelMap(parcels: [q], fires: [for (final x in pf) x.f], aspect: 16 / 9),
        Padding(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              Expanded(child: Text(nm(q['name']), style: Theme.of(context).textTheme.titleMedium)),
              LevelTag(pl),
            ]),
            Text('${q['id']} · ${t('ha', {'n': fmtHa(q['ha'])})} · ${t('use_${q['use']}')}', style: TextStyle(fontFamily: mono, fontSize: 12, color: k.ink3)),
            const SizedBox(height: 6),
            kv(t('sector'), z != null ? '${z['id']} · ${nm(z['name'])}' : ''),
            if (sensor != null)
              kv(t('ow_sensor'),
                  '${sensor.n['id']} · ${sensor.d > 0 ? t('km_n', {'n': km(sensor.d)}) : t('ow_inside')}${isSilent(sensor.n) ? ' · ${t('state_silent')}' : ''}'),
            if (pf.isNotEmpty)
              kv(t('ow_fires'), [for (final x in pf) '${t('fire_n', {'id': x.f['id']})} · ${t('ow_where', {'d': km(x.d), 'dir': I18n.dir(bearing(c, x.f))})}'].join('\n')),
          ]),
        ),
      ]),
    );
  }
}

/// A satellite crop around some parcels, with the fires close enough to matter and the sensors around.
class ParcelMap extends StatelessWidget {
  final List<Json> parcels, fires;
  final double aspect;
  final bool labels;
  const ParcelMap({super.key, required this.parcels, required this.fires, this.aspect = 16 / 9, this.labels = false});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context);
    final xs = <double>[], ys = <double>[];
    for (final q in parcels) {
      for (final p in (q['poly'] as List)) {
        xs.add(_d(p[0]));
        ys.add(_d(p[1]));
      }
    }
    for (final f in fires) {
      xs.add(_d(f['x']));
      ys.add(_d(f['y']));
    }
    final x0 = xs.reduce(math.min), x1 = xs.reduce(math.max), y0 = ys.reduce(math.min), y1 = ys.reduce(math.max);
    // at least about 3.5 km across, so a parcel is seen with what is around it
    final pad = math.max(x1 - x0, y1 - y0) * .15 + 30;
    var w = math.max(math.max(x1 - x0 + pad * 2, 3500 / Basemap.mPerPx), (y1 - y0 + pad * 2) * aspect);
    var h = w / aspect;
    final cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    final box = Rect.fromCenter(center: Offset(cx, cy), width: w, height: h);
    return AspectRatio(
      aspectRatio: aspect,
      child: LayoutBuilder(builder: (context, c) {
        final s = c.maxWidth / box.width;
        return ClipRect(
          child: Stack(children: [
            Positioned(
              left: -box.left * s, top: -box.top * s, width: Basemap.w * s, height: Basemap.h * s,
              child: ColorFiltered(
                colorFilter: const ColorFilter.matrix([.78, .06, .01, 0, -10, .04, .76, .02, 0, -10, .03, .05, .70, 0, -10, 0, 0, 0, 1, 0]),
                child: Image.asset('assets/map/bargou.jpg', fit: BoxFit.fill),
              ),
            ),
            Positioned.fill(
              child: CustomPaint(painter: _ParcelP(st, parcels, fires, box, s, labels, st.lang)),
            ),
          ]),
        );
      }),
    );
  }
}

class _ParcelP extends CustomPainter {
  final Store st;
  final List<Json> parcels, fires;
  final Rect box;
  final double s;
  final bool labels;
  final String lang;
  _ParcelP(this.st, this.parcels, this.fires, this.box, this.s, this.labels, this.lang);
  @override
  void paint(Canvas c, Size size) {
    final k = Tok.night;
    Offset o(Object? x, Object? y) => Offset((_d(x) - box.left) * s, (_d(y) - box.top) * s);
    final stroke = Paint()..style = PaintingStyle.stroke..strokeJoin = StrokeJoin.round;
    // Labels are drawn last, most important first, each kept inside the frame and moved (or, for a sensor,
    // dropped) when it would cover one already placed.
    final fireL = <(String, List<Offset>, double)>[], parcelL = <(String, List<Offset>, double)>[], nodeL = <(String, List<Offset>, double)>[];
    for (final n in st.list('nodes')) {
      final p = o(n['x'], n['y']);
      if (!(Offset.zero & size).contains(p)) continue;
      c.drawCircle(p, 5, Paint()..color = isSilent(n) ? const Color(0xFF6B7682) : const Color(0xFFEEF0F5));
      c.drawCircle(p, 5, stroke..color = const Color(0xFF05070B)..strokeWidth = 1.5);
      nodeL.add((n['id'] as String, [p + const Offset(8, -6), p + const Offset(8, 4)], 10));
    }
    for (final q in parcels) {
      final path = Path();
      final pts = q['poly'] as List;
      for (var i = 0; i < pts.length; i++) {
        final p = o(pts[i][0], pts[i][1]);
        i == 0 ? path.moveTo(p.dx, p.dy) : path.lineTo(p.dx, p.dy);
      }
      path.close();
      final col = k.level(parcelLevel(st, q));
      c.drawPath(path, Paint()..color = col.withOpacity(.22));
      c.drawPath(path, stroke..color = const Color(0xCC050605)..strokeWidth = 4.5);
      c.drawPath(path, stroke..color = col..strokeWidth = 2.5);
      if (labels) {
        var top = double.infinity, bot = -double.infinity;
        for (final p in pts) {
          top = math.min(top, _d(p[1]));
          bot = math.max(bot, _d(p[1]));
        }
        final ce = polyCentre(pts);
        parcelL.add((nm(q['name']), [o(ce['x'], top) - const Offset(0, 14), o(ce['x'], bot) + const Offset(0, 14)], 12));
      }
    }
    for (final f in fires) {
      for (final e in ((f['spread'] as List?) ?? const [])) {
        c.save();
        c.translate((_d(e['cx']) - box.left) * s, (_d(e['cy']) - box.top) * s);
        c.rotate(_d(e['rot']) * math.pi / 180);
        final r = Rect.fromCenter(center: Offset.zero, width: 2 * _d(e['rx']) * s, height: 2 * _d(e['ry']) * s);
        c.drawOval(r, Paint()..color = const Color(0xFFFF5A4E).withOpacity(e['min'] == 30 ? .28 : .14));
        c.drawOval(r, stroke..color = const Color(0xFFFFB3AD)..strokeWidth = 1.5);
        c.restore();
      }
      final p = o(f['x'], f['y']);
      c.drawCircle(p, 8, Paint()..color = k.fireFill);
      c.drawCircle(p, 8, stroke..color = Colors.white..strokeWidth = 2);
      fireL.add((t('fire_n', {'id': f['id']}), [p - const Offset(0, 20), p + const Offset(0, 20)], 12));
    }
    final placed = <Rect>[];
    void lay(List<(String, List<Offset>, double)> ls, {required bool center, required bool mono, required bool must, required Color col}) {
      for (final (txt, spots, fs) in ls) {
        for (var i = 0; i < spots.length; i++) {
          final r = _label(c, txt, spots[i], fs, col, size, placed, center: center, mono: mono, force: must && i == spots.length - 1);
          if (r != null) {
            placed.add(r);
            break;
          }
        }
      }
    }

    lay(fireL, center: true, mono: false, must: true, col: Colors.white);
    lay(parcelL, center: true, mono: false, must: true, col: Colors.white);
    lay(nodeL, center: false, mono: true, must: false, col: k.ink);
  }

  /// Draws the label at [at] unless it would cover one in [taken] (then returns null), sliding it inside the frame.
  Rect? _label(Canvas c, String s, Offset at, double fs, Color col, Size size, List<Rect> taken,
      {bool center = false, bool mono = false, bool force = false}) {
    final fam = mono ? 'PlexMono' : (lang == 'ar' ? 'PlexArabic' : 'Plex');
    TextPainter tp(Paint? fg) => TextPainter(
          text: TextSpan(text: s, style: TextStyle(fontSize: fs, fontFamily: fam, fontWeight: FontWeight.w600, color: fg == null ? col : null, foreground: fg)),
          textDirection: lang == 'ar' ? TextDirection.rtl : TextDirection.ltr,
          maxLines: 1,
          ellipsis: '…',
        )..layout(maxWidth: math.max(0, size.width - 8));
    final b = tp(null);
    final o = center ? at - Offset(b.width / 2, b.height / 2) : at;
    final r0 = o & Size(b.width, b.height);
    final dx = r0.left < 4 ? 4 - r0.left : (r0.right > size.width - 4 ? size.width - 4 - r0.right : 0.0);
    final dy = r0.top < 2 ? 2 - r0.top : (r0.bottom > size.height - 2 ? size.height - 2 - r0.bottom : 0.0);
    final r = r0.shift(Offset(dx, dy));
    if (!force && taken.any((t) => t.inflate(2).overlaps(r))) return null;
    final a = tp(Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3
      ..color = const Color(0xE0070807));
    a.paint(c, r.topLeft);
    b.paint(c, r.topLeft);
    return r;
  }

  @override
  bool shouldRepaint(_ParcelP o) => true;
}

/// Rows in one card, separated by hairlines.
class _Rows extends StatelessWidget {
  final List<Widget> rows;
  const _Rows(this.rows);
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return Panel(
      padding: EdgeInsets.zero,
      child: Column(children: [
        for (var i = 0; i < rows.length; i++) ...[if (i > 0) Divider(color: k.line, indent: 16, endIndent: 16), rows[i]],
      ]),
    );
  }
}

class _Row extends StatelessWidget {
  final IconData icon;
  final String title;
  final List<String> sub;
  final bool hot, subMono;
  final String? pill;
  final Color? pillColor;
  final Widget? action;
  final TextDirection? titleDir;
  const _Row({required this.icon, required this.title, this.sub = const [], this.hot = false, this.subMono = false, this.pill, this.pillColor, this.action, this.titleDir});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 12),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Padding(padding: const EdgeInsets.only(top: 2), child: Icon(icon, size: 18, color: hot ? k.fire : k.ink3)),
        const SizedBox(width: 12),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title, textDirection: titleDir, style: TextStyle(fontWeight: FontWeight.w500, color: hot ? k.fireInk : k.ink)),
            for (final s in sub)
              Padding(
                padding: const EdgeInsets.only(top: 2),
                child: Text(s,
                    textDirection: subMono ? TextDirection.ltr : null,
                    style: TextStyle(fontSize: 12, color: k.ink3, fontFamily: subMono ? mono : null)),
              ),
            if (action != null) Padding(padding: const EdgeInsets.only(top: 8), child: action!),
          ]),
        ),
        if (pill != null && pill!.isNotEmpty) ...[
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
            decoration: BoxDecoration(borderRadius: BorderRadius.circular(6), border: Border.all(color: (pillColor ?? k.ink3).withOpacity(.4))),
            child: Text(pill!, style: TextStyle(fontSize: 11, color: pillColor ?? k.ink2)),
          ),
        ],
      ]),
    );
  }
}

class _Small extends StatelessWidget {
  final String label;
  final bool danger;
  final VoidCallback onTap;
  const _Small(this.label, {this.danger = false, required this.onTap});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return OutlinedButton(
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(40, 36),
        padding: const EdgeInsets.symmetric(horizontal: 12),
        foregroundColor: danger ? Colors.white : k.ink2,
        backgroundColor: danger ? k.fireFill : null,
        side: BorderSide(color: danger ? k.fireFill : k.line2),
        textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w500),
      ),
      onPressed: onTap,
      child: Text(label),
    );
  }
}

// ---------- forms, in a bottom sheet ----------

void showForm(BuildContext context, Widget form) {
  showModalBottomSheet(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    builder: (c) => Padding(padding: EdgeInsets.only(bottom: MediaQuery.of(c).viewInsets.bottom), child: form),
  );
}

/// The frame every form shares: a title, fields, the node's error in words, one action.
class FormFrame extends StatelessWidget {
  final String title, go;
  final String? sub, error;
  final List<Widget> children;
  final bool busy, danger;
  final VoidCallback onGo;
  const FormFrame({super.key, required this.title, required this.go, required this.children, required this.onGo, this.sub, this.error, this.busy = false, this.danger = false});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
        Text(title, style: Theme.of(context).textTheme.titleLarge),
        if (sub != null) Padding(padding: const EdgeInsets.only(top: 4), child: Text(sub!, style: TextStyle(color: k.ink2))),
        const SizedBox(height: 16),
        ...children,
        if (error != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Row(children: [
              Icon(Icons.error_outline_rounded, size: 18, color: k.fire),
              const SizedBox(width: 8),
              Expanded(child: Text(error!, style: TextStyle(color: k.fireInk, fontSize: 13))),
            ]),
          ),
        const SizedBox(height: 16),
        // Stacked, full width: the main action first, and long labels in French or Arabic never wrap.
        FilledButton(
          style: danger ? FilledButton.styleFrom(backgroundColor: k.fireFill, foregroundColor: Colors.white) : null,
          onPressed: busy ? null : onGo,
          child: Text(busy ? t('login_wait') : go, textAlign: TextAlign.center),
        ),
        const SizedBox(height: 8),
        OutlinedButton(onPressed: () => Navigator.pop(context), child: Text(t('cancel'))),
      ]),
    );
  }
}

class Label extends StatelessWidget {
  final String text;
  const Label(this.text, {super.key});
  @override
  Widget build(BuildContext context) =>
      Padding(padding: const EdgeInsets.only(bottom: 6, top: 4), child: Text(text, style: TextStyle(fontSize: 13, fontWeight: FontWeight.w500, color: context.tok.ink2)));
}

class Hint extends StatelessWidget {
  final String text;
  const Hint(this.text, {super.key});
  @override
  Widget build(BuildContext context) => Padding(padding: const EdgeInsets.only(top: 8), child: Text(text, style: TextStyle(fontSize: 12, color: context.tok.ink3)));
}

/// One choice among a few, as large rows: easier to hit than a menu.
class Choices<T> extends StatelessWidget {
  final List<(T, String, String?)> items;
  final T value;
  final void Function(T) onChanged;
  const Choices({super.key, required this.items, required this.value, required this.onChanged});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return Container(
      decoration: BoxDecoration(borderRadius: BorderRadius.circular(10), border: Border.all(color: k.line2)),
      child: Column(children: [
        for (var i = 0; i < items.length; i++) ...[
          if (i > 0) Divider(color: k.line, height: 1),
          RadioListTile<T>(
            value: items[i].$1,
            groupValue: value,
            onChanged: (v) => onChanged(v as T),
            activeColor: k.ink,
            dense: true,
            title: Text(items[i].$2, style: const TextStyle(fontSize: 14)),
            subtitle: items[i].$3 == null ? null : Text(items[i].$3!, style: TextStyle(fontSize: 12, color: k.ink3)),
          ),
        ],
      ]),
    );
  }
}

mixin _Sends<W extends StatefulWidget> on State<W> {
  bool busy = false;
  String? error;
  void send(Json action, String done) {
    setState(() {
      busy = true;
      error = null;
    });
    final nav = Navigator.of(context);
    Scope.read(context).request(action, (r) {
      if (!mounted) return;
      if (r['ok'] != true) {
        final s = r['s'];
        setState(() {
          busy = false;
          error = t('fe_${r['error'] ?? 'denied'}', {'n': s is num ? (s / 60).ceil() : 5});
        });
        return;
      }
      nav.pop();
      toast(context, done);
    });
  }
}

class ReportForm extends StatefulWidget {
  const ReportForm({super.key});
  @override
  State<ReportForm> createState() => _ReportFormState();
}

class _ReportFormState extends State<ReportForm> with _Sends {
  String kind = 'smoke';
  String? where;
  final note = TextEditingController();
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context);
    final mine = myParcels(st);
    where ??= mine.isNotEmpty ? mine.first['id'] as String : null;
    return FormFrame(
      title: t('rp_btn'),
      go: t('rp_send'),
      danger: true,
      busy: busy,
      error: error,
      onGo: () {
        if (where == null) return setState(() => error = t('fe_parcel_bad'));
        send({'type': 'report', 'kind': kind, 'parcel': where, 'note': note.text}, t('rp_sent'));
      },
      children: [
        Label(t('rp_what')),
        Choices<String>(items: [('smoke', t('rp_smoke'), null), ('fire', t('rp_fire'), null)], value: kind, onChanged: (v) => setState(() => kind = v)),
        const SizedBox(height: 12),
        Label(t('rp_where')),
        if (mine.isEmpty)
          Text(t('ow_no_parcel'), style: TextStyle(color: context.tok.ink2))
        else
          Choices<String>(
            items: [for (final q in mine) (q['id'] as String, nm(q['name']), '${q['id']} · ${t('use_${q['use']}')}')],
            value: where!,
            onChanged: (v) => setState(() => where = v),
          ),
        const SizedBox(height: 12),
        TextField(controller: note, maxLength: 140, maxLines: 2, decoration: InputDecoration(labelText: t('rp_note'), hintText: t('rp_note_ph'))),
        Hint('${t('rp_hint')} ${t('ow_198')}'),
      ],
    );
  }
}

class BurnForm extends StatefulWidget {
  const BurnForm({super.key});
  @override
  State<BurnForm> createState() => _BurnFormState();
}

class _BurnFormState extends State<BurnForm> with _Sends {
  String? parcel;
  DateTime day = DateTime.now().add(const Duration(days: 1));
  TimeOfDay start = const TimeOfDay(hour: 8, minute: 0);
  int hours = 3;
  final note = TextEditingController();

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final mine = myParcels(st);
    parcel ??= mine.isNotEmpty ? mine.first['id'] as String : null;
    final danger = (((st.state?['weather'] as Map?)?['danger']) ?? 0) >= 2;
    final ml = MaterialLocalizations.of(context);
    Widget pick(String label, String value, VoidCallback on) => Expanded(
          child: InkWell(
            onTap: on,
            borderRadius: BorderRadius.circular(10),
            child: InputDecorator(
              decoration: InputDecoration(labelText: label),
              child: Text(value, textDirection: TextDirection.ltr, style: const TextStyle(fontFamily: mono)),
            ),
          ),
        );
    return FormFrame(
      title: t('bn_btn'),
      go: t('bn_send'),
      busy: busy,
      error: error,
      onGo: () {
        final s = DateTime(day.year, day.month, day.day, start.hour, start.minute).millisecondsSinceEpoch;
        send({'type': 'burn_declare', 'parcel': parcel, 'start': s, 'end': s + hours * 3600000, 'note': note.text}, t('bn_sent'));
      },
      children: [
        DropdownButtonFormField<String>(
          value: parcel,
          decoration: InputDecoration(labelText: t('bn_parcel')),
          dropdownColor: k.raise,
          items: [for (final q in mine) DropdownMenuItem(value: q['id'] as String, child: Text(nm(q['name'])))],
          onChanged: (v) => setState(() => parcel = v),
        ),
        const SizedBox(height: 12),
        Row(children: [
          pick(t('bn_date'), '${pad2(day.day)}/${pad2(day.month)}', () async {
            final now = DateTime.now();
            final d = await showDatePicker(context: context, initialDate: day, firstDate: now, lastDate: now.add(const Duration(days: 14)));
            if (d != null) setState(() => day = d);
          }),
          const SizedBox(width: 8),
          pick(t('bn_start'), ml.formatTimeOfDay(start, alwaysUse24HourFormat: true), () async {
            final v = await showTimePicker(context: context, initialTime: start);
            if (v != null) setState(() => start = v);
          }),
          const SizedBox(width: 8),
          Expanded(
            child: DropdownButtonFormField<int>(
              value: hours,
              decoration: InputDecoration(labelText: t('bn_dur')),
              dropdownColor: k.raise,
              items: [for (var n = 1; n <= 8; n++) DropdownMenuItem(value: n, child: Text(t('bn_h', {'n': n})))],
              onChanged: (v) => setState(() => hours = v ?? 3),
            ),
          ),
        ]),
        Hint(t('bn_rules')),
        const SizedBox(height: 12),
        TextField(controller: note, maxLength: 140, maxLines: 2, decoration: InputDecoration(labelText: t('bn_note'), hintText: t('bn_note_ph'))),
        if (danger)
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Icon(Icons.warning_amber_rounded, size: 18, color: k.watch),
            const SizedBox(width: 8),
            Expanded(child: Text(t('bn_danger_warn'), style: TextStyle(fontSize: 13, color: k.watch))),
          ]),
        Hint(t('bn_hint')),
      ],
    );
  }
}

class _LangPick extends StatelessWidget {
  final String value;
  final void Function(String) onChanged;
  const _LangPick(this.value, this.onChanged);
  @override
  Widget build(BuildContext context) => DropdownButtonFormField<String>(
        value: value,
        decoration: InputDecoration(labelText: t('ct_lang')),
        dropdownColor: context.tok.raise,
        items: [for (final l in ['ar', 'fr']) DropdownMenuItem(value: l, child: Text(langName[l]!))],
        onChanged: (v) => onChanged(v ?? 'ar'),
      );
}

class ContactForm extends StatefulWidget {
  const ContactForm({super.key});
  @override
  State<ContactForm> createState() => _ContactFormState();
}

class _ContactFormState extends State<ContactForm> with _Sends {
  final name = TextEditingController(), phone = TextEditingController();
  String lang = 'ar';
  @override
  Widget build(BuildContext context) => FormFrame(
        title: t('ct_title'),
        go: t('ct_add'),
        busy: busy,
        error: error,
        onGo: () {
          if (name.text.trim().isEmpty) return setState(() => error = t('fe_name_empty'));
          send({'type': 'contact_add', 'name': name.text, 'phone': phone.text, 'lang': lang}, t('ct_saved'));
        },
        children: [
          TextField(controller: name, maxLength: 60, decoration: InputDecoration(labelText: t('ct_name'), counterText: '')),
          const SizedBox(height: 4),
          TextField(
            controller: phone,
            keyboardType: TextInputType.phone,
            textDirection: TextDirection.ltr,
            decoration: InputDecoration(labelText: t('ct_phone'), hintText: '+216 XX XXX XXX'),
          ),
          const SizedBox(height: 12),
          _LangPick(lang, (v) => setState(() => lang = v)),
          Hint(t('ct_hint')),
        ],
      );
}

class MeForm extends StatefulWidget {
  const MeForm({super.key});
  @override
  State<MeForm> createState() => _MeFormState();
}

class _MeFormState extends State<MeForm> with _Sends {
  late final TextEditingController phone;
  late String lang;
  @override
  void initState() {
    super.initState();
    final me = (Scope.read(context).state?['me'] as Map?) ?? const {};
    phone = TextEditingController(text: me['phone'] != null ? fmtPhone(me['phone'] as String) : '');
    lang = (me['sms_lang'] ?? 'ar') as String;
  }

  @override
  Widget build(BuildContext context) => FormFrame(
        title: t('me_title'),
        go: t('ac_save'),
        busy: busy,
        error: error,
        onGo: () => send({'type': 'contact_self', 'phone': phone.text, 'sms_lang': lang}, t('ct_saved')),
        children: [
          TextField(
            controller: phone,
            keyboardType: TextInputType.phone,
            textDirection: TextDirection.ltr,
            decoration: InputDecoration(labelText: t('ct_phone'), hintText: '+216 XX XXX XXX'),
          ),
          const SizedBox(height: 12),
          _LangPick(lang, (v) => setState(() => lang = v)),
          Hint(t('me_hint')),
        ],
      );
}

// ---------- the response team: burn requests from landowners ----------

class BurnRequests extends StatelessWidget {
  const BurnRequests({super.key});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final now = DateTime.now().millisecondsSinceEpoch;
    final list = st.list('burns').where((b) {
      return b['status'] == 'declared' ||
          (b['status'] == 'approved' && (b['end'] as num) > now) ||
          (b['decided_at'] != null && now - (b['decided_at'] as num) < 24 * 3600e3);
    }).toList()
      ..sort((a, b) {
        final d = (b['status'] == 'declared' ? 1 : 0) - (a['status'] == 'declared' ? 1 : 0);
        return d != 0 ? d : (a['start'] as num).compareTo(b['start'] as num);
      });
    if (list.isEmpty) return const SizedBox.shrink();
    final wait = list.where((b) => b['status'] == 'declared').length;
    final danger = (((st.state?['weather'] as Map?)?['danger']) ?? 0) >= 2;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      const SizedBox(height: 16),
      SectionHead(t('bq_title'), trailing: wait > 0 ? '$wait' : null),
      Padding(padding: const EdgeInsets.fromLTRB(4, 0, 4, 8), child: Text(t('bq_hint'), style: TextStyle(fontSize: 13, color: k.ink2))),
      _Rows([
        for (final b in list)
          () {
            final bp = st.byId('parcels', b['parcel']);
            final s = b['status'] == 'approved'
                ? (now < (b['start'] as num) ? 'next' : now > (b['end'] as num) ? 'done' : 'now')
                : b['status'] as String;
            return _Row(
              icon: Icons.local_fire_department_outlined,
              hot: s == 'now',
              title: bp != null ? nm(bp['name']) : b['parcel'] as String,
              sub: [
                '${burnWhen(b)} · ${b['zone']} · ${b['node']}',
                t('bq_by', {'u': userName(st, b['by'])}),
                if ((b['note'] ?? '') != '') b['note'] as String,
                if (b['status'] == 'refused') t('bn_reason', {'r': burnReason(b)}),
                if (b['decided_by'] != null)
                  t('bq_decided', {
                    's': t(b['status'] == 'refused' ? 'ow_burn_refused' : 'bq_accepted'),
                    'u': userName(st, b['decided_by']),
                    't': dhm(b['decided_at'] as num),
                  }),
                if (b['status'] == 'declared' && danger) t('bq_danger'),
              ],
              pill: t(b['status'] == 'declared' ? 'bq_wait' : 'ow_burn_$s'),
              pillColor: b['status'] == 'declared' ? k.watch : s == 'now' ? k.fire : s == 'refused' ? k.fireInk : k.calm,
              action: b['status'] == 'declared' && st.canAct
                  ? Wrap(spacing: 8, children: [
                      FilledButton(
                        style: FilledButton.styleFrom(
                          minimumSize: const Size(40, 36),
                          padding: const EdgeInsets.symmetric(horizontal: 14),
                          textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w500),
                        ),
                        onPressed: () => st.request({'type': 'burn_decide', 'burn': b['id'], 'ok': true}, (r) {
                          if (context.mounted) toast(context, r['ok'] == true ? t('bq_ok_done') : t('fe_${r['error'] ?? 'denied'}'));
                        }),
                        child: Text(t('bq_ok')),
                      ),
                      _Small(t('bq_no'), onTap: () => showForm(context, RefuseForm(b['id'] as String))),
                    ])
                  : null,
            );
          }(),
      ]),
    ]);
  }
}

class RefuseForm extends StatefulWidget {
  final String id;
  const RefuseForm(this.id, {super.key});
  @override
  State<RefuseForm> createState() => _RefuseFormState();
}

class _RefuseFormState extends State<RefuseForm> with _Sends {
  String why = 'danger';
  final other = TextEditingController();
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context);
    final b = st.byId('burns', widget.id);
    if (b == null || b['status'] != 'declared') return const SizedBox(height: 80);
    final bp = st.byId('parcels', b['parcel']);
    String cap(String s) => s.isEmpty ? s : s[0].toUpperCase() + s.substring(1);
    return FormFrame(
      title: t('bq_no_t', {'p': bp != null ? nm(bp['name']) : b['parcel']}),
      sub: '${burnWhen(b)} · ${t('bq_by', {'u': userName(st, b['by'])})}',
      go: t('bq_no'),
      danger: true,
      busy: busy,
      error: error,
      onGo: () {
        if (why == 'other' && other.text.trim().isEmpty) return setState(() => error = t('fe_reason_empty'));
        send({'type': 'burn_decide', 'burn': widget.id, 'ok': false, 'reason': why == 'other' ? other.text.trim() : why}, t('bq_no_done'));
      },
      children: [
        Label(t('bq_why')),
        Choices<String>(
          items: [for (final r in ['danger', 'wind', 'crews']) (r, cap(t('bn_why_$r')), null), ('other', t('bq_other'), null)],
          value: why,
          onChanged: (v) => setState(() => why = v),
        ),
        const SizedBox(height: 12),
        if (why == 'other') TextField(controller: other, maxLength: 140, maxLines: 2, decoration: InputDecoration(labelText: t('bq_other'), hintText: t('bq_other_ph'))),
        Hint(t('bq_no_hint')),
      ],
    );
  }
}
