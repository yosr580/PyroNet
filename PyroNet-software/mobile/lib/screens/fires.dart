import 'package:flutter/material.dart';
import '../i18n.dart';
import '../main.dart';
import '../store.dart';
import '../theme.dart';
import '../widgets.dart';
import 'alerts.dart' show userName;
import 'camera.dart' show CamClipButton;

List<Json> activeFires(Store st) {
  final l = st.list('fires').where((f) => f['status'] == 'active').toList();
  l.sort((a, b) => ((a['rank'] ?? 999) as num).compareTo((b['rank'] ?? 999) as num));
  return l;
}

String means(Json? m) {
  if (m == null) return '';
  String pl(String key, int n) => n == 1 ? t('${key}1', {'n': n}) : t(key, {'n': n});
  return [
    if ((m['tankers'] ?? 0) > 0) pl('tankers', m['tankers'] as int),
    if ((m['crews'] ?? 0) > 0) pl('crews', m['crews'] as int),
  ].join(I18n.rtl ? '، ' : ', ');
}

class FiresPage extends StatefulWidget {
  final void Function(Json) onZoom;
  const FiresPage({super.key, required this.onZoom});
  @override
  State<FiresPage> createState() => _FiresPageState();
}

class _FiresPageState extends State<FiresPage> {
  String? armed; // "out" asks for a second tap

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final fires = activeFires(st);
    final now = DateTime.now().millisecondsSinceEpoch;
    final out = st.list('fires').where((f) => f['status'] == 'out' && now - ((f['out_at'] ?? 0) as num) < 24 * 3600e3).toList()
      ..sort((a, b) => (b['out_at'] as num).compareTo(a['out_at'] as num));
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
      children: [
        SectionHead(t('fires'), trailing: fires.isEmpty ? null : '${fires.length}'),
        if (fires.length > 1)
          Padding(padding: const EdgeInsets.fromLTRB(4, 0, 4, 8), child: Text(t('advise'), style: Theme.of(context).textTheme.bodySmall)),
        if (fires.isEmpty) Empty(Icons.check_circle_outline_rounded, t('no_fires')),
        for (var i = 0; i < fires.length; i++) ...[
          _FireCard(fires[i], i: i, n: fires.length, armed: armed == fires[i]['id'], onArm: (id) => setState(() => armed = id), onZoom: widget.onZoom),
          const SizedBox(height: 8),
        ],
        if (out.isNotEmpty) ...[
          const SizedBox(height: 16),
          SectionHead(t('fx_out_list')),
          Panel(
            padding: EdgeInsets.zero,
            child: Column(children: [
              for (var i = 0; i < out.length; i++) ...[
                if (i > 0) Divider(color: k.line, indent: 16, endIndent: 16),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                  child: Row(children: [
                    Icon(Icons.check_rounded, size: 18, color: k.calm),
                    const SizedBox(width: 10),
                    Expanded(child: Text('${t('fire_n', {'id': out[i]['id']})} · ${nm(st.byId('zones', out[i]['zone'])?['name'])}', style: TextStyle(color: k.ink2))),
                    Text(hm(out[i]['out_at'] as num), textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, fontSize: 12, color: k.ink3)),
                  ]),
                ),
              ],
            ]),
          ),
        ],
      ],
    );
  }
}

class _FireCard extends StatelessWidget {
  final Json f;
  final int i, n;
  final bool armed;
  final void Function(String?) onArm;
  final void Function(Json) onZoom;
  const _FireCard(this.f, {required this.i, required this.n, required this.armed, required this.onArm, required this.onZoom});

  void setState(BuildContext context, Store st, String to) {
    final id = f['id'] as String;
    if (to == 'out' && !armed) {
      onArm(id);
      return;
    }
    onArm(null);
    st.request({'type': 'fire_${to == 'contained' ? 'contain' : to == 'out' ? 'out' : 'reopen'}', 'fire': id}, (r) {
      if (!context.mounted) return;
      final k = context.tok;
      if (r['ok'] == true) {
        toast(context, t('fx_done_$to', {'id': id}),
            icon: to == 'active' ? Icons.local_fire_department_outlined : Icons.check_rounded, color: to == 'active' ? k.fire : k.calm);
      } else if (r['error'] != 'denied') {
        toast(context, t('fx_closed'), icon: Icons.info_outline_rounded, color: k.watch);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok, tt = Theme.of(context).textTheme;
    final ham = st.byId('hamlets', f['hamlet']);
    final held = f['phase'] == 'contained';
    final rank = f['rank'];
    final rtl = I18n.rtl;
    final route = ((f['route'] as List?) ?? const []).map((id) => nm(st.byId('roads', id)?['name'])).join(rtl ? ' ← ' : ' → ');
    String evac;
    final ev = f['evac'];
    if (ev is Map) {
      final road = st.byId('roads', ev['road']);
      var to = st.byId('hamlets', ev['to']);
      if (to != null && road != null && nm(road['name']).contains(nm(to['name']))) to = null;
      evac = t(to != null ? 'evac_txt' : 'evac_txt2', {'d': I18n.dir(ev['dir'] as num), 'r': nm(road?['name']), 'h': nm(to?['name'])});
    } else {
      evac = t('evac_none');
    }
    final reach = (f['homes'] ?? 0) > 0
        ? '${t('homes', {'n': f['homes']})} · ${t('people', {'n': f['people']})} · ${t('reached_in', {'n': f['arrival']})}'
        : t('no_reach');

    Widget fact(String label, String v) => Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            SizedBox(width: 88, child: Text(label, style: TextStyle(fontSize: 13, color: k.ink3))),
            Expanded(child: Text(v, style: const TextStyle(fontSize: 14))),
          ]),
        );

    return Panel(
      edge: held ? k.watch : k.fire,
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Container(
            width: 32, height: 32,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: rank == 1 ? k.fireFill : k.bg3,
              borderRadius: BorderRadius.circular(8),
            ),
            child: Text('${rank ?? '–'}', style: TextStyle(fontFamily: mono, fontWeight: FontWeight.w500, color: rank == 1 ? Colors.white : k.ink)),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('${t('fire_n', {'id': f['id']})}${ham != null ? ' · ${nm(ham['name'])}' : ''}', style: tt.titleMedium),
              const SizedBox(height: 2),
              held
                  ? Text('${t('fx_contained')} · ${t('fx_since', {'t': hm(f['contained_at'] as num?), 'u': userName(st, f['contained_by'])})}',
                      style: TextStyle(fontSize: 13, color: k.watch))
                  : Text(reach, style: TextStyle(fontSize: 13, color: (f['homes'] ?? 0) > 0 ? k.fireInk : k.ink2)),
            ]),
          ),
          const SizedBox(width: 8),
          RefTag(zone: f['zone'] as String?, node: f['node'] as String?, onTap: () => onZoom(f)),
        ]),
        const SizedBox(height: 16),
        fact(t('means'), means(f['means'] as Json?)),
        if (route.isNotEmpty) fact(t('route'), route),
        fact(t('evac'), evac),
        Theme(
          data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
          child: ExpansionTile(
            tilePadding: EdgeInsets.zero,
            childrenPadding: const EdgeInsets.only(bottom: 8),
            dense: true,
            iconColor: k.ink2,
            collapsedIconColor: k.ink3,
            title: Text(t('reasons'), style: TextStyle(fontSize: 14, color: k.ink2)),
            expandedCrossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (final r in ((f['reasons'] as List?) ?? const []))
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 3),
                  child: Text('·  ${_reason(st, r as List)}', style: TextStyle(fontSize: 13, color: k.ink2)),
                ),
              Text('·  ${t('intensity')}${t('colon')}${t('int${f['intensity']}')}', style: TextStyle(fontSize: 13, color: k.ink2)),
            ],
          ),
        ),
        if (f['overridden'] != null)
          Padding(padding: const EdgeInsets.only(bottom: 8), child: Text(t('changed_by', {'u': userName(st, f['overridden'])}), style: tt.bodySmall)),
        Wrap(spacing: 8, runSpacing: 8, children: [
          OutlinedButton.icon(
            onPressed: () => onZoom(f),
            icon: const Icon(Icons.place_outlined, size: 18),
            label: Text(t('see_map')),
          ),
          CamClipButton(f['alert'] ?? f['id']),
        ]),
        if (st.canAct) ...[
          const SizedBox(height: 12),
          Divider(color: k.line),
          const SizedBox(height: 8),
          Wrap(spacing: 8, runSpacing: 8, children: [
            if (i > 0)
              _Small(Icons.arrow_upward_rounded, t('move_up'), () => st.request({'type': 'rank', 'fire': f['id'], 'dir': 'up'})),
            if (i < n - 1)
              _Small(Icons.arrow_downward_rounded, t('move_down'), () => st.request({'type': 'rank', 'fire': f['id'], 'dir': 'down'})),
            held
                ? _Small(Icons.local_fire_department_outlined, t('fx_reopen'), () => setState(context, st, 'active'))
                : _Small(Icons.check_rounded, t('fx_contain'), () => setState(context, st, 'contained')),
            _Small(Icons.close_rounded, t(armed ? 'fx_out_sure' : 'fx_out'), () => setState(context, st, 'out'), danger: armed),
          ]),
        ],
      ]),
    );
  }

  String _reason(Store st, List r) {
    final v = r.length > 1 && r[1] is Map ? Map<String, Object?>.from(r[1] as Map) : <String, Object?>{};
    if (v['h'] != null) v['h'] = nm(st.byId('hamlets', v['h'])?['name']);
    return t(r[0] as String, v);
  }
}

class _Small extends StatelessWidget {
  final IconData icon;
  final String label;
  final VoidCallback onTap;
  final bool danger;
  const _Small(this.icon, this.label, this.onTap, {this.danger = false});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return OutlinedButton.icon(
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(40, 40),
        padding: const EdgeInsets.symmetric(horizontal: 12),
        foregroundColor: danger ? Colors.white : k.ink2,
        backgroundColor: danger ? k.fireFill : null,
        side: BorderSide(color: danger ? k.fireFill : k.line2),
        textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w500),
      ),
      onPressed: onTap,
      icon: Icon(icon, size: 16),
      label: Text(label),
    );
  }
}
