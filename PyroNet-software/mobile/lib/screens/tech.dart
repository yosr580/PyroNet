import 'dart:math' as math;
import 'package:flutter/material.dart';
import '../i18n.dart';
import '../main.dart';
import '../store.dart';
import '../theme.dart';
import '../widgets.dart';
import 'alerts.dart' show userName;
import 'camera.dart';
import 'map_view.dart' show isSilent;

/// The technician: the health of every sensor, two hours of readings, the system links and the chain test.
class TechPage extends StatefulWidget {
  final void Function(Json) onZoom;
  const TechPage({super.key, required this.onZoom});
  @override
  State<TechPage> createState() => _TechPageState();
}

class _TechPageState extends State<TechPage> {
  String? mon;
  int range = 120;

  String monNode(Store st) {
    final nodes = st.list('nodes');
    if (mon != null && st.byId('nodes', mon) != null) return mon!;
    final hot = [...nodes]..sort((a, b) => ((b['level'] ?? 0) as num).compareTo((a['level'] ?? 0) as num));
    return hot.isNotEmpty && (hot.first['level'] ?? 0) > 1 ? hot.first['id'] as String : (nodes.isNotEmpty ? nodes.first['id'] as String : '');
  }

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final nodes = st.list('nodes');
    final silent = nodes.where(isSilent).length, low = nodes.where((n) => (n['battery'] ?? 100) < 30).length;
    final queue = st.list('messages').where((m) => const {'queued', 'sending', 'failed'}.contains(m['status'])).length;
    final byId = [...nodes]..sort((a, b) => (a['id'] as String).compareTo(b['id'] as String));
    final worst = [...nodes]
      ..sort((a, b) {
        final s = (isSilent(b) ? 1 : 0) - (isSilent(a) ? 1 : 0);
        if (s != 0) return s;
        final bt = ((a['battery'] ?? 101) as num).compareTo((b['battery'] ?? 101) as num);   // mains-powered (PyroNet) last
        return bt != 0 ? bt : (a['id'] as String).compareTo(b['id'] as String);
      });
    final id = monNode(st);
    final running = st.list('tests').any((x) => x['status'] == 'running');

    Widget readout(String label, int v, int? of, Color tone) => Expanded(
          child: Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(color: k.bg1, borderRadius: BorderRadius.circular(12), border: Border.all(color: k.line)),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(label, maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 12, color: k.ink3)),
              const SizedBox(height: 4),
              Text.rich(TextSpan(children: [
                TextSpan(text: '$v', style: TextStyle(fontFamily: mono, fontSize: 22, fontWeight: FontWeight.w500, color: tone)),
                if (of != null) TextSpan(text: '/$of', style: TextStyle(fontFamily: mono, fontSize: 13, color: k.ink3)),
              ]), textDirection: TextDirection.ltr),
            ]),
          ),
        );

    return ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 24), children: [
      SectionHead(t('tc_title')),
      Row(children: [
        readout(t('tc_reporting'), nodes.length - silent, nodes.length, silent > 0 ? k.watch : k.ink),
        const SizedBox(width: 8),
        readout(t('tc_silent'), silent, null, silent > 0 ? k.fire : k.ink),
      ]),
      const SizedBox(height: 8),
      Row(children: [
        readout(t('tc_low'), low, null, low > 0 ? k.watch : k.ink),
        const SizedBox(width: 8),
        readout(t('tc_queue'), queue, null, queue > 0 ? k.watch : k.ink),
      ]),
      const SizedBox(height: 12),
      GridView.count(
        crossAxisCount: 4,
        shrinkWrap: true,
        physics: const NeverScrollableScrollPhysics(),
        mainAxisSpacing: 8,
        crossAxisSpacing: 8,
        childAspectRatio: 1.05,
        children: [for (final n in byId) _Cell(n, on: n['id'] == id, onTap: () => setState(() => mon = n['id'] as String))],
      ),
      const SizedBox(height: 20),
      _Monitor(nodeId: id, range: range, onNode: (v) => setState(() => mon = v), onRange: (v) => setState(() => range = v), onZoom: widget.onZoom),
      const SizedBox(height: 20),
      SectionHead(t('tc_system')),
      Panel(
        padding: EdgeInsets.zero,
        child: Column(children: [
          _Link(t('tc_gateway'), t('tc_gw_${st.link == Link.live ? (st.state?['mode'] == 'sim' ? 'demo' : 'ok') : 'lost'}'),
              st.link != Link.live ? 'fail' : st.state?['mode'] == 'sim' ? 'sim' : 'ok'),
          Divider(color: k.line, indent: 16, endIndent: 16),
          () {
            final f = (st.state?['firms'] as Map?) ?? const {}, s = (f['status'] ?? 'off') as String;
            return _Link(t('firms_l'), '${t('firms_$s')}${f['updated'] != null ? ' · ${t('firms_upd', {'t': hm(f['updated'] as num)})}' : ''}',
                s == 'ok' ? 'ok' : s == 'off' ? 'off' : 'warn');
          }(),
          for (final cm in st.list('cameras')) ...[
            Divider(color: k.line, indent: 16, endIndent: 16),
            _Link(
              nm(cm['name']),
              cm['sim'] == true
                  ? t('cam_sim')
                  : cm['online'] == true
                      ? t('cam_live')
                      : cm['last'] != null
                          ? t('cam_since', {'t': hm(cm['last'] as num)})
                          : t('cam_offline'),
              cm['sim'] == true ? 'sim' : cm['online'] == true ? 'ok' : 'fail',
              action: TextButton.icon(
                onPressed: () => openCam(context, cm['id'] as String),
                icon: const Icon(Icons.videocam_outlined, size: 18),
                label: Text(t('cam_watch')),
              ),
            ),
          ],
        ]),
      ),
      const SizedBox(height: 20),
      const _Chain(),
      const SizedBox(height: 20),
      SectionHead(t('tc_list'), trailing: '${nodes.length}'),
      Panel(
        padding: EdgeInsets.zero,
        child: Column(children: [
          for (var i = 0; i < worst.length; i++) ...[
            if (i > 0) Divider(color: k.line, indent: 16, endIndent: 16),
            _NodeRow(worst[i], running: running, onZoom: widget.onZoom),
          ],
        ]),
      ),
    ]);
  }
}

/// Battery as five cells, like the gauge on the sensor box.
class Cells extends StatelessWidget {
  final num? battery;          // null: a mains-powered PyroNet field node
  const Cells(this.battery, {super.key});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    final battery = this.battery;
    if (battery == null) return Text(t('fd_mains'), style: TextStyle(fontSize: 11, color: k.ink3));
    final on = math.max(battery > 0 ? 1 : 0, (battery / 20).round());
    final c = battery < 30 ? k.watch : k.ink2;
    return Row(mainAxisSize: MainAxisSize.min, textDirection: TextDirection.ltr, children: [
      for (var i = 0; i < 5; i++)
        Container(
          width: 5, height: 9,
          margin: const EdgeInsets.only(right: 2),
          decoration: BoxDecoration(color: i < on ? c : k.line2, borderRadius: BorderRadius.circular(1)),
        ),
    ]);
  }
}

class _Cell extends StatelessWidget {
  final Json n;
  final bool on;
  final VoidCallback onTap;
  const _Cell(this.n, {required this.on, required this.onTap});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    final q = isSilent(n), lo = (n['battery'] ?? 100) < 30;
    final edge = q ? k.fire : lo ? k.watch : k.line;
    return Material(
      color: on ? k.bg3 : k.bg1,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10), side: BorderSide(color: on ? k.ink2 : edge, width: on || q || lo ? 1.5 : 1)),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(10),
        child: Padding(
          padding: const EdgeInsets.all(8),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
            Text(n['id'] as String, style: TextStyle(fontFamily: mono, fontSize: 13, fontWeight: FontWeight.w500, color: q ? k.fireInk : k.ink)),
            Cells(n['battery'] as num?),
            Text(ago(n['last'] as num), maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 10, color: k.ink3)),
          ]),
        ),
      ),
    );
  }
}

class _Link extends StatelessWidget {
  final String title, sub, state; // ok | sim | warn | fail | off
  final Widget? action;
  const _Link(this.title, this.sub, this.state, {this.action});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    final c = state == 'ok' ? k.calm : state == 'sim' ? k.watch : state == 'fail' ? k.fire : state == 'warn' ? k.susp : k.ink3;
    return Padding(
      padding: const EdgeInsetsDirectional.fromSTEB(16, 12, 8, 12),
      child: Row(children: [
        Container(
          width: 10, height: 10,
          decoration: BoxDecoration(color: c, shape: BoxShape.circle, boxShadow: [if (state != 'off') BoxShadow(color: c.withOpacity(.45), blurRadius: 6)]),
        ),
        const SizedBox(width: 12),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title, style: const TextStyle(fontWeight: FontWeight.w500)),
            Text(sub, style: TextStyle(fontSize: 12, color: k.ink3)),
          ]),
        ),
        if (action != null) action!,
      ]),
    );
  }
}

class _NodeRow extends StatelessWidget {
  final Json n;
  final bool running;
  final void Function(Json) onZoom;
  const _NodeRow(this.n, {required this.running, required this.onZoom});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final z = st.byId('zones', n['zone']);
    final q = isSilent(n), lo = (n['battery'] ?? 100) < 30;
    final last = n['test'] as Map?;
    return Padding(
      padding: const EdgeInsetsDirectional.fromSTEB(16, 12, 8, 12),
      child: Row(children: [
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              RefTag(node: n['id'] as String, onTap: () => onZoom(n)),
              const SizedBox(width: 8),
              Expanded(child: Text(nm(z?['name']), maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 13, color: k.ink2))),
            ]),
            const SizedBox(height: 6),
            Row(children: [
              Cells(n['battery'] as num?),
              const SizedBox(width: 6),
              Text(n['battery'] == null ? '' : '${n['battery']}%', style: TextStyle(fontFamily: mono, fontSize: 12, color: k.ink2)),
              const SizedBox(width: 12),
              Text(ago(n['last'] as num), style: TextStyle(fontSize: 12, color: k.ink3)),
            ]),
            if (q || lo)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text('${t(q ? 'state_silent' : 'state_ok')} · ${t(q ? 'tc_visit' : 'tc_check')}',
                    style: TextStyle(fontSize: 12, color: q ? k.fireInk : k.watch)),
              ),
            if (last != null)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(t(last['ok'] == true ? 'ch_last_ok_t' : 'ch_last_fail_t', {'t': hm(last['ts'] as num)}),
                    style: TextStyle(fontSize: 12, color: last['ok'] == true ? k.calm : k.fireInk)),
              ),
          ]),
        ),
        if (st.role == 'tech')
          OutlinedButton.icon(
            style: OutlinedButton.styleFrom(minimumSize: const Size(40, 40), padding: const EdgeInsets.symmetric(horizontal: 12)),
            onPressed: running
                ? null
                : () => st.request({'type': 'chain_test', 'node': n['id']}, (r) {
                      if (r['ok'] != true && r['error'] == 'busy' && context.mounted) toast(context, t('ch_busy'), icon: Icons.timelapse_rounded, color: k.watch);
                    }),
            icon: const Icon(Icons.monitor_heart_outlined, size: 16),
            label: Text(t('ch_go')),
          ),
      ]),
    );
  }
}

/// The last chain test, step by step.
class _Chain extends StatelessWidget {
  const _Chain();

  String info(Json s, String node) {
    final i = (s['info'] as Map?) ?? const {};
    switch (s['status']) {
      case 'run':
        return t('ch_running');
      case 'skip':
        return t('ch_skipped');
      case 'wait':
        return '';
    }
    switch (s['k']) {
      case 'radio':
        return s['status'] == 'ok' ? t('ch_radio_ok', {'rssi': i['rssi'], 'hops': i['hops'], 'rt': i['rt']}) : t('ch_radio_fail', {'n': node, 'tries': i['tries']});
      case 'sensor':
        return t('ch_sensor_ok', {'bat': i['bat']});
      case 'central':
        return t('ch_central_ok');
      case 'sms':
        return s['status'] == 'ok' ? t('ch_sms_ok', {'s': I18n.num1(i['s'])}) : t('ch_sms_fail', {'st': t('st_${i['status']}')});
      case 'screen':
        return t('ch_screen_ok', {'rt': i['rt']});
    }
    return '';
  }

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final tests = st.list('tests');
    final x = tests.isNotEmpty ? tests.first : null;
    String secs(num ms) => '${I18n.num1((ms / 1000).toStringAsFixed(1))} s';
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      SectionHead(t('ch_title'), trailing: x == null ? null : '${x['id']} · ${x['node']}'),
      Panel(
        child: x == null
            ? Text(t('ch_intro'), style: TextStyle(color: k.ink2, fontSize: 13))
            : Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                for (final s in ((x['steps'] as List?) ?? const []).cast<Json>())
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 6),
                    child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      _StepDot(s['status'] as String),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Text(t('ch_${s['k']}', {'n': x['node']}), style: const TextStyle(fontWeight: FontWeight.w500, fontSize: 14)),
                          if (info(s, x['node'] as String).isNotEmpty)
                            Text(info(s, x['node'] as String), style: TextStyle(fontSize: 12, color: k.ink3)),
                        ]),
                      ),
                      if (s['ms'] != null) Text(secs(s['ms'] as num), style: TextStyle(fontFamily: mono, fontSize: 12, color: k.ink3)),
                    ]),
                  ),
                const SizedBox(height: 8),
                Divider(color: k.line),
                const SizedBox(height: 8),
                () {
                  final by = t('ch_by', {'u': userName(st, x['by']), 't': hm(x['ts'] as num)});
                  final total = ((x['end'] ?? nowMs()) as num) - (x['ts'] as num);
                  final ok = x['status'] == 'ok', failed = x['status'] == 'failed';
                  final title = ok
                      ? t('ch_ok', {'n': x['node'], 's': secs(total)})
                      : failed
                          ? t('ch_fail', {'n': x['node'], 'step': t('ch_${x['fail']}_s')})
                          : t('ch_run', {'n': x['node']});
                  return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Icon(ok ? Icons.check_circle_outline_rounded : failed ? Icons.error_outline_rounded : Icons.timelapse_rounded,
                        size: 20, color: ok ? k.calm : failed ? k.fire : k.ink2),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        Text(title, style: TextStyle(fontWeight: FontWeight.w500, color: failed ? k.fireInk : k.ink)),
                        Text(failed ? '${t('ch_fail_${x['fail']}', {'n': x['node']})} · $by' : by, style: TextStyle(fontSize: 12, color: k.ink3)),
                      ]),
                    ),
                  ]);
                }(),
              ]),
      ),
    ]);
  }
}

class _StepDot extends StatelessWidget {
  final String s;
  const _StepDot(this.s);
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    final c = s == 'ok' ? k.calm : s == 'fail' ? k.fire : s == 'run' ? k.watch : k.ink3;
    final ic = s == 'ok' ? Icons.check_rounded : s == 'fail' ? Icons.close_rounded : s == 'skip' ? Icons.remove_rounded : null;
    return Container(
      width: 22, height: 22,
      decoration: BoxDecoration(color: c.withOpacity(.15), shape: BoxShape.circle, border: Border.all(color: c.withOpacity(.5))),
      child: ic == null ? Center(child: Container(width: 6, height: 6, decoration: BoxDecoration(color: c, shape: BoxShape.circle))) : Icon(ic, size: 14, color: c),
    );
  }
}

// ---------- monitoring: every value a box measures, on one time axis, with one crosshair ----------

class _Spec {
  final String u;
  final double span;
  final bool zero;
  final int d;
  const _Spec(this.u, this.span, {this.zero = false, this.d = 0});
}

const _mon = {
  'pm': _Spec('µg/m³', 20, zero: true),
  'co': _Spec('ppm', 2, zero: true, d: 1),
  'ir': _Spec('%', 10, zero: true),
  'th': _Spec('°C', 10),
  't': _Spec('°C', 6, d: 1),
  'rh': _Spec('%', 20),
  'bat': _Spec('%', 10),
  'rssi': _Spec('dBm', 10),
};

String fmtV(num? v, String k) => v == null ? '—' : I18n.num1(_mon[k]!.d > 0 ? v.toStringAsFixed(_mon[k]!.d) : '${v.round()}');

class _Monitor extends StatefulWidget {
  final String nodeId;
  final int range;
  final void Function(String) onNode;
  final void Function(int) onRange;
  final void Function(Json) onZoom;
  const _Monitor({required this.nodeId, required this.range, required this.onNode, required this.onRange, required this.onZoom});
  @override
  State<_Monitor> createState() => _MonitorState();
}

class _MonitorState extends State<_Monitor> {
  double? hx; // crosshair, 0..1 across every chart

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final T = st.state?['telemetry'] as Map?;
    final n = st.byId('nodes', widget.nodeId);
    final series = (T?['series'] as Map?)?[widget.nodeId] as Map?;
    if (T == null || n == null || series == null) return const SizedBox.shrink();
    final stepMs = (T['step'] as num).toDouble(), endT = (T['end'] as num).toDouble();
    final all = (series['pm'] as List).length;
    var N = math.min(widget.range, all);
    final from = all - N;
    final times = [for (var i = 0; i < N; i++) endT - (N - 1 - i) * stepMs];
    final data = {for (final key in _mon.keys) key: [for (final v in (series[key] as List).sublist(from)) v as num?]};
    // the box's live reading, newer than the last stored sample: a scenario or a fire shows at once
    final read = n['read'] as Map?;
    if (read != null && n['read_ts'] != null && (n['read_ts'] as num) > endT && !isSilent(n)) {
      times.add((n['read_ts'] as num).toDouble());
      final lv = {...read, 'bat': n['battery'], 'rssi': n['rssi']};
      for (final key in _mon.keys) {
        final v = lv[key];
        data[key]!.add(v is num ? v : null);
      }
      N++;
    }
    final t0 = times.first, span = math.max(1.0, times.last - t0);
    final xs = [for (final x in times) (x - t0) / span];
    int? hi;
    if (hx != null) {
      hi = 0;
      for (var j = 1; j < N; j++) {
        if ((xs[j] - hx!).abs() < (xs[hi!] - hx!).abs()) hi = j;
      }
    }
    final z = st.byId('zones', n['zone']);
    final q = isSilent(n);

    Widget seg() => Container(
          padding: const EdgeInsets.all(3),
          decoration: BoxDecoration(color: k.bg2, borderRadius: BorderRadius.circular(10), border: Border.all(color: k.line)),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            for (final (v, label) in [(60, t('r_30')), (120, t('r_60')), (240, t('r_120'))])
              GestureDetector(
                onTap: () => widget.onRange(v),
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                  decoration: BoxDecoration(color: v == widget.range ? k.bg1 : null, borderRadius: BorderRadius.circular(7),
                      border: Border.all(color: v == widget.range ? k.line2 : Colors.transparent)),
                  child: Text(label, style: TextStyle(fontSize: 12, fontWeight: FontWeight.w500, color: v == widget.range ? k.ink : k.ink3)),
                ),
              ),
          ]),
        );

    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Row(children: [Expanded(child: Text(t('mon_title'), style: Theme.of(context).textTheme.titleMedium)), seg()]),
      const SizedBox(height: 12),
      SizedBox(
        height: 36,
        child: ListView(scrollDirection: Axis.horizontal, children: [
          for (final x in st.list('nodes'))
            Padding(
              padding: const EdgeInsetsDirectional.only(end: 6),
              child: ChoiceChip(
                label: Text(x['id'] as String, style: TextStyle(fontFamily: mono, fontSize: 12, color: x['id'] == widget.nodeId ? k.page : k.ink)),
                selected: x['id'] == widget.nodeId,
                showCheckmark: false,
                selectedColor: k.ink,
                backgroundColor: k.bg1,
                side: BorderSide(color: isSilent(x) ? k.fire : ((x['level'] ?? 0) > 1 ? k.susp : k.line2)),
                onSelected: (_) => widget.onNode(x['id'] as String),
              ),
            ),
        ]),
      ),
      const SizedBox(height: 8),
      Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
        RefTag(zone: n['zone'] as String?, node: n['id'] as String, onTap: () => widget.onZoom(n)),
        Text(nm(z?['name']), style: TextStyle(fontSize: 13, color: k.ink2)),
        Text(t(q ? 'state_silent' : 'state_ok'), style: TextStyle(fontSize: 12, color: q ? k.fireInk : k.calm)),
        Text(t('mon_every', {'s': (stepMs / 1000).round()}), style: TextStyle(fontSize: 12, color: k.ink3)),
        if (st.state?['mode'] != 'live') Text(t('sim_data'), style: TextStyle(fontSize: 12, color: k.watch)),
      ]),
      const SizedBox(height: 12),
      // time runs left to right on a chart in every language
      Directionality(
        textDirection: TextDirection.ltr,
        child: LayoutBuilder(builder: (context, box) {
          final w = (box.maxWidth - 8) / 2;
          void at(Offset p) => setState(() => hx = (p.dx / w).clamp(0.0, 1.0));
          return Wrap(spacing: 8, runSpacing: 8, children: [
            for (final key in _mon.keys)
              SizedBox(
                width: w,
                child: GestureDetector(
                  onHorizontalDragStart: (d) => at(d.localPosition),
                  onHorizontalDragUpdate: (d) => at(d.localPosition),
                  onHorizontalDragEnd: (_) => setState(() => hx = null),
                  onTapDown: (d) => at(d.localPosition),
                  onTapUp: (_) => Future.delayed(const Duration(seconds: 2), () {
                    if (mounted) setState(() => hx = null);
                  }),
                  child: _Chart(keyName: key, v: data[key]!, xs: xs, times: times, hi: hi),
                ),
              ),
          ]);
        }),
      ),
    ]);
  }
}

class _Chart extends StatelessWidget {
  final String keyName;
  final List<num?> v;
  final List<double> xs, times;
  final int? hi;
  const _Chart({required this.keyName, required this.v, required this.xs, required this.times, this.hi});
  @override
  Widget build(BuildContext context) {
    final k = context.tok, sp = _mon[keyName]!;
    num? cur;
    for (final x in v.reversed) {
      if (x != null) {
        cur = x;
        break;
      }
    }
    final shown = hi != null ? v[hi!] : cur;
    return Container(
      padding: const EdgeInsets.fromLTRB(10, 8, 10, 6),
      decoration: BoxDecoration(color: k.bg1, borderRadius: BorderRadius.circular(12), border: Border.all(color: k.line)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          Expanded(child: Text(t('m_$keyName'), maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 12, color: k.ink2))),
          Text.rich(TextSpan(children: [
            TextSpan(text: fmtV(shown, keyName), style: TextStyle(fontFamily: mono, fontSize: 14, fontWeight: FontWeight.w500, color: k.ink)),
            TextSpan(text: ' ${sp.u}', style: TextStyle(fontSize: 10, color: k.ink3)),
          ])),
        ]),
        const SizedBox(height: 6),
        SizedBox(height: 64, child: CustomPaint(painter: _ChartP(keyName, v, xs, hi, k))),
        const SizedBox(height: 4),
        Row(children: [
          Text(hm(times.first), style: TextStyle(fontFamily: mono, fontSize: 9, color: k.ink3)),
          const Spacer(),
          Text(hi != null ? clock(times[hi!]) : hm(times.last), style: TextStyle(fontFamily: mono, fontSize: 9, color: hi != null ? k.ink : k.ink3)),
        ]),
      ]),
    );
  }
}

class _ChartP extends CustomPainter {
  final String key;
  final List<num?> v;
  final List<double> xs;
  final int? hi;
  final Tok k;
  _ChartP(this.key, this.v, this.xs, this.hi, this.k);
  @override
  void paint(Canvas c, Size s) {
    final sp = _mon[key]!;
    final has = v.whereType<num>().toList();
    var lo = has.isEmpty ? 0.0 : has.reduce(math.min).toDouble(), hiV = has.isEmpty ? 1.0 : has.reduce(math.max).toDouble();
    if (sp.zero) lo = math.min(lo, 0);
    if (hiV - lo < sp.span) {
      final mid = (hiV + lo) / 2;
      lo = sp.zero ? math.max(0, math.min(lo, mid - sp.span / 2)) : mid - sp.span / 2;
      hiV = lo + sp.span;
    }
    final pad = (hiV - lo) * .08;
    if (!(sp.zero && lo == 0)) lo -= pad;
    hiV += pad;
    final grid = Paint()..color = k.line..strokeWidth = 1;
    for (final g in [0.0, .5, 1.0]) {
      c.drawLine(Offset(0, g * s.height), Offset(s.width, g * s.height), grid);
    }
    final p = Path();
    var pen = false;
    Offset? last;
    for (var i = 0; i < v.length; i++) {
      final x = v[i];
      if (x == null) {
        pen = false;
        continue;
      }
      final o = Offset(xs[i] * s.width, s.height - (x - lo) / (hiV - lo) * s.height);
      pen ? p.lineTo(o.dx, o.dy) : p.moveTo(o.dx, o.dy);
      pen = true;
      last = o;
    }
    c.drawPath(p, Paint()
      ..color = k.series
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.6
      ..strokeJoin = StrokeJoin.round);
    if (last != null && hi == null) {
      c.drawCircle(last, 4, Paint()..color = k.bg1);
      c.drawCircle(last, 3, Paint()..color = k.series);
    }
    final lab = TextStyle(fontFamily: 'PlexMono', fontSize: 9, color: k.ink3);
    TextPainter(text: TextSpan(text: fmtV(hiV, key), style: lab), textDirection: TextDirection.ltr)
      ..layout()
      ..paint(c, const Offset(2, 1));
    final lt = TextPainter(text: TextSpan(text: fmtV(lo, key), style: lab), textDirection: TextDirection.ltr)..layout();
    lt.paint(c, Offset(2, s.height - lt.height - 1));
    if (hi != null) {
      final x = xs[hi!] * s.width;
      c.drawLine(Offset(x, 0), Offset(x, s.height), Paint()
        ..color = k.ink2
        ..strokeWidth = 1);
      final y = v[hi!];
      if (y != null) {
        final o = Offset(x, s.height - (y - lo) / (hiV - lo) * s.height);
        c.drawCircle(o, 4, Paint()..color = k.bg1);
        c.drawCircle(o, 3, Paint()..color = k.series);
      }
    }
    if (has.isEmpty) {
      final tp = TextPainter(text: TextSpan(text: t('mon_none'), style: TextStyle(fontSize: 11, color: k.ink3)), textDirection: TextDirection.ltr)..layout();
      tp.paint(c, s.center(Offset.zero) - Offset(tp.width / 2, tp.height / 2));
    }
  }

  @override
  bool shouldRepaint(_ChartP o) => true;
}
