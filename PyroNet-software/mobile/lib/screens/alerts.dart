import 'dart:async';
import 'dart:math' as math;
import 'package:flutter/material.dart';
import '../i18n.dart';
import '../main.dart';
import '../store.dart';
import '../theme.dart';
import '../widgets.dart';
import 'camera.dart' show CamClipButton;
import 'owner.dart' show BurnRequests;

String alertTitle(Json a) => t(
    a['source'] == 'sat'
        ? 'alert_sat'
        : a['source'] == 'report'
            ? (a['kind'] == 'fire' ? 'alert_rep_fire' : 'alert_rep_smoke')
            : 'alert_smoke',
    {'n': a['node']});

IconData alertIcon(Json a) => a['source'] == 'sat'
    ? Icons.satellite_alt_outlined
    : a['source'] == 'report'
        ? Icons.visibility_outlined
        : Icons.sensors_rounded;

/// One reason for an alert, in words: ['cue_plume', {p: 62}].
String cue(List c) {
  final v = c.length > 1 ? c[1] : null;
  if (v is! Map) return t(c[0] as String);
  final o = <String, Object?>{};
  v.forEach((k, x) {
    if (x is Map) {
      x = nm(x);
    } else {
      x = I18n.num1(x);
    }
    o[k as String] = x;
  });
  return t(c[0] as String, o);
}

List<Json> pendingAlerts(Store st) =>
    st.list('alerts').where((a) => a['status'] == 'pending' || a['status'] == 'planned_burn').toList();

class AlertsPage extends StatelessWidget {
  final void Function(Json) onZoom;
  const AlertsPage({super.key, required this.onZoom});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final open = pendingAlerts(st);
    final done = st.list('alerts').where((a) => !open.contains(a)).take(8).toList();
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
      children: [
        SectionHead(t('alerts'), trailing: open.isEmpty ? null : '${open.length}'),
        if (open.isEmpty) Empty(Icons.check_circle_outline_rounded, t('no_alerts')),
        for (final a in open) ...[AlertCard(a, onZoom: onZoom), const SizedBox(height: 8)],
        const BurnRequests(),
        if (done.isNotEmpty) ...[
          const SizedBox(height: 16),
          SectionHead(t('m_recent')),
          Panel(
            padding: EdgeInsets.zero,
            child: Column(children: [
              for (var i = 0; i < done.length; i++) ...[
                if (i > 0) Divider(color: k.line, indent: 16, endIndent: 16),
                _DoneRow(done[i]),
              ],
            ]),
          ),
        ],
      ],
    );
  }
}

class _DoneRow extends StatelessWidget {
  final Json a;
  const _DoneRow(this.a);
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    final s = a['status'];
    final c = s == 'confirmed' ? k.fire : s == 'rejected' ? k.ink3 : k.watch;
    return InkWell(
      onTap: () => openAlert(context, a['id'] as String),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        child: Row(children: [
          Icon(alertIcon(a), size: 18, color: k.ink3),
          const SizedBox(width: 10),
          Expanded(child: Text(alertTitle(a), style: TextStyle(color: k.ink2), overflow: TextOverflow.ellipsis)),
          const SizedBox(width: 8),
          Text(t(s == 'confirmed' ? 'st_confirmed' : s == 'rejected' ? 'st_rejected' : 'st_burn'), style: TextStyle(fontSize: 12, color: c)),
          const SizedBox(width: 10),
          Text(hm(a['ts'] as num), textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, fontSize: 12, color: k.ink3)),
        ]),
      ),
    );
  }
}

class AlertCard extends StatelessWidget {
  final Json a;
  final void Function(Json) onZoom;
  const AlertCard(this.a, {super.key, required this.onZoom});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final z = st.byId('zones', a['zone']);
    final burn = a['status'] == 'planned_burn';
    return Panel(
      edge: burn ? k.watch : k.susp,
      onTap: () => openAlert(context, a['id'] as String),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          burn ? LevelTag(1, text: t('st_burn')) : const LevelTag(2),
          const SizedBox(width: 8),
          RefTag(zone: a['zone'] as String?, node: a['node'] as String?, onTap: () => onZoom(a)),
          const Spacer(),
          Text(ago(a['ts'] as num), style: TextStyle(fontSize: 12, color: k.ink3)),
        ]),
        const SizedBox(height: 12),
        Row(children: [
          Icon(alertIcon(a), size: 18, color: k.ink2),
          const SizedBox(width: 8),
          Expanded(child: Text(alertTitle(a), style: Theme.of(context).textTheme.titleMedium)),
        ]),
        const SizedBox(height: 2),
        Text(nm(z?['name']), style: TextStyle(color: k.ink2, fontSize: 13)),
        if (!burn && a['escalate_at'] != null) ...[
          const SizedBox(height: 12),
          Row(children: [
            Countdown(a, size: 36),
            const SizedBox(width: 10),
            Expanded(child: Text(t('auto_in'), style: TextStyle(fontSize: 13, color: k.ink2))),
          ]),
        ],
      ]),
    );
  }
}

/// Time left before the node escalates on its own: a ring that empties, and the seconds.
class Countdown extends StatefulWidget {
  final Json a;
  final double size;
  const Countdown(this.a, {super.key, this.size = 88});
  @override
  State<Countdown> createState() => _CountdownState();
}

class _CountdownState extends State<Countdown> {
  late final Timer tick = Timer.periodic(const Duration(milliseconds: 250), (_) => setState(() {}));
  @override
  void dispose() {
    tick.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final k = context.tok, a = widget.a;
    final end = (a['escalate_at'] as num).toDouble(), total = math.max(1.0, end - (a['ts'] as num));
    final left = math.max(0.0, end - DateTime.now().millisecondsSinceEpoch);
    final secs = (left / 1000).ceil();
    final big = widget.size > 60;
    return SizedBox(
      width: widget.size,
      height: widget.size,
      child: CustomPaint(
        painter: _Ring(left / total, k.line2, secs <= 10 ? k.fire : k.susp, big ? 5 : 3.5),
        child: Center(
          child: Text(secs >= 60 ? '${secs ~/ 60}:${pad2(secs % 60)}' : '$secs',
              textDirection: TextDirection.ltr,
              style: TextStyle(fontFamily: mono, fontSize: big ? 20 : 12, fontWeight: FontWeight.w500, color: k.ink,
                  fontFeatures: const [FontFeature.tabularFigures()])),
        ),
      ),
    );
  }
}

class _Ring extends CustomPainter {
  final double v, w;
  final Color track, c;
  _Ring(this.v, this.track, this.c, this.w);
  @override
  void paint(Canvas canvas, Size s) {
    final r = Rect.fromLTWH(w / 2, w / 2, s.width - w, s.height - w);
    final p = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = w
      ..strokeCap = StrokeCap.round;
    canvas.drawArc(r, 0, 2 * math.pi, false, p..color = track);
    if (v > 0) canvas.drawArc(r, -math.pi / 2, 2 * math.pi * v.clamp(0, 1), false, p..color = c);
  }

  @override
  bool shouldRepaint(_Ring o) => o.v != v || o.c != c;
}

void openAlert(BuildContext context, String id) {
  showModalBottomSheet(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    builder: (_) => AlertSheet(id: id),
  );
}

class AlertSheet extends StatefulWidget {
  final String id;
  const AlertSheet({super.key, required this.id});
  @override
  State<AlertSheet> createState() => _AlertSheetState();
}

class _AlertSheetState extends State<AlertSheet> {
  bool rejecting = false, busy = false;

  void act(Store st, Json msg, String done, {Color? color, IconData icon = Icons.check_rounded}) {
    setState(() => busy = true);
    final nav = Navigator.of(context), msgr = ScaffoldMessenger.of(context);
    st.request(msg, (r) {
      if (!mounted) return;
      setState(() => busy = false);
      if (r['ok'] == true) {
        nav.maybePop();
        msgr.showSnackBar(SnackBar(content: Row(children: [Icon(icon, size: 18, color: color), const SizedBox(width: 10), Expanded(child: Text(done))])));
      } else {
        msgr.showSnackBar(SnackBar(content: Text(t(r['error'] == 'offline' ? 'conn_lost' : 'not_allowed'))));
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok, tt = Theme.of(context).textTheme;
    final a = st.byId('alerts', widget.id);
    if (a == null) return const SizedBox(height: 120);
    final z = st.byId('zones', a['zone']);
    final cues = ((a['cues'] as List?) ?? const []).cast<List>();
    final pending = a['status'] == 'pending';
    final corr = a['corroborated'] == true;
    return DraggableScrollableSheet(
      expand: false,
      initialChildSize: .78,
      maxChildSize: .95,
      minChildSize: .4,
      builder: (context, sc) => ListView(
        controller: sc,
        padding: const EdgeInsets.fromLTRB(20, 0, 20, 24),
        children: [
          Row(children: [
            const LevelTag(2),
            const SizedBox(width: 8),
            RefTag(zone: a['zone'] as String?, node: a['node'] as String?),
            const Spacer(),
            Text(hm(a['ts'] as num), textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, fontSize: 13, color: k.ink3)),
          ]),
          const SizedBox(height: 16),
          Text(alertTitle(a), style: tt.titleLarge),
          const SizedBox(height: 2),
          Text(nm(z?['name']), style: TextStyle(color: k.ink2)),
          const SizedBox(height: 20),
          Text(t('why'), style: tt.titleMedium),
          const SizedBox(height: 8),
          Row(children: [
            Icon(corr ? Icons.verified_outlined : Icons.info_outline_rounded, size: 18, color: corr ? k.calm : k.ink3),
            const SizedBox(width: 8),
            Expanded(child: Text(t(corr ? 'two_cues' : 'one_cue'), style: TextStyle(color: corr ? k.calm : k.ink2))),
          ]),
          const SizedBox(height: 8),
          for (final c in cues)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Container(width: 5, height: 5, decoration: BoxDecoration(color: k.ink3, shape: BoxShape.circle)),
                ),
                const SizedBox(width: 12),
                Expanded(child: Text(cue(c))),
              ]),
            ),
          if (a['score'] != null) ...[
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(color: k.bg2, borderRadius: BorderRadius.circular(10), border: Border.all(color: k.line)),
              child: Row(children: [
                Expanded(child: Text(t('d_score'), style: TextStyle(fontSize: 13, color: k.ink2))),
                Text('${I18n.num1(a['score'])} / 100', textDirection: TextDirection.ltr,
                    style: TextStyle(fontFamily: mono, fontSize: 13, color: k.ink, fontFeatures: const [FontFeature.tabularFigures()])),
                const SizedBox(width: 16),
                Text('${t('d_fwi')} ${a['fwi'] ?? '–'}', textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, fontSize: 13, color: k.ink2)),
              ]),
            ),
          ],
          const SizedBox(height: 16),
          Align(alignment: AlignmentDirectional.centerStart, child: CamClipButton(a['id'])),
          const SizedBox(height: 16),
          if (pending) ...[
            if (a['escalate_at'] != null)
              Row(children: [
                Countdown(a),
                const SizedBox(width: 16),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(t('auto_in'), style: tt.titleMedium),
                    const SizedBox(height: 2),
                    Text(t('cd_hint'), style: tt.bodySmall),
                  ]),
                ),
              ])
            else
              Text(t('no_auto'), style: TextStyle(color: k.ink2)),
            const SizedBox(height: 20),
            if (!st.canAct)
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(color: k.bg2, borderRadius: BorderRadius.circular(10)),
                child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Icon(Icons.visibility_outlined, size: 18, color: k.ink2),
                  const SizedBox(width: 10),
                  Expanded(child: Text('${t('read_only')} ${t('read_only_d')}', style: TextStyle(color: k.ink2, fontSize: 13))),
                ]),
              )
            else
              AnimatedSwitcher(
                duration: const Duration(milliseconds: 180),
                child: rejecting
                    ? Column(key: const ValueKey('rj'), crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                        Text(t('reject_why'), style: tt.titleMedium),
                        const SizedBox(height: 12),
                        for (final r in ['rj_burn', 'rj_false', 'rj_other']) ...[
                          OutlinedButton(
                            onPressed: busy ? null : () => act(st, {'type': 'reject', 'alert': a['id'], 'reason': r}, t('st_rejected')),
                            child: Text(t(r)),
                          ),
                          const SizedBox(height: 8),
                        ],
                        TextButton(onPressed: () => setState(() => rejecting = false), child: Text(t('cancel'))),
                      ])
                    : Row(key: const ValueKey('act'), children: [
                        Expanded(
                          child: FilledButton.icon(
                            style: FilledButton.styleFrom(backgroundColor: k.fireFill, foregroundColor: Colors.white, minimumSize: const Size(48, 56)),
                            onPressed: busy
                                ? null
                                : () => act(st, {'type': 'confirm', 'alert': a['id']}, t('st_confirmed'),
                                    color: k.fire, icon: Icons.local_fire_department_outlined),
                            icon: const Icon(Icons.local_fire_department_outlined, size: 20),
                            label: Text(t('confirm')),
                          ),
                        ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: OutlinedButton(
                            style: OutlinedButton.styleFrom(minimumSize: const Size(48, 56)),
                            onPressed: busy ? null : () => setState(() => rejecting = true),
                            child: Text(t('reject')),
                          ),
                        ),
                      ]),
              ),
          ] else
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(color: k.bg2, borderRadius: BorderRadius.circular(10)),
              child: Text.rich(TextSpan(children: [
                TextSpan(
                    text: t(a['status'] == 'confirmed' ? 'st_confirmed' : a['status'] == 'rejected' ? 'st_rejected' : 'st_burn'),
                    style: const TextStyle(fontWeight: FontWeight.w500)),
                if (a['by'] != null) TextSpan(text: ' · ${userName(st, a['by'])}', style: TextStyle(color: k.ink2)),
              ])),
            ),
        ],
      ),
    );
  }
}

String userName(Store st, Object? id) {
  if (id == 'system') return t('system');
  return (st.byId('users', id)?['name'] ?? id ?? '').toString();
}
