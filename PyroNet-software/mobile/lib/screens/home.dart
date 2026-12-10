import 'package:flutter/material.dart';
import '../i18n.dart';
import '../main.dart';
import '../store.dart';
import '../theme.dart';
import '../widgets.dart';
import 'alerts.dart';
import 'fires.dart';
import 'map_view.dart';
import 'settings.dart';
import 'camera.dart';
import 'tech.dart';
import 'owner.dart';
import 'accounts.dart';

const responseRoles = {'civil', 'ranger', 'municipal'};

int overallLevel(Store st) {
  var l = 0;
  for (final z in st.list('zones')) {
    l = l > (z['level'] ?? 0) ? l : (z['level'] ?? 0) as int;
  }
  if (st.list('fires').any((f) => f['status'] == 'active')) l = 3;
  return l;
}

/// One screen per role, like the web dashboard. The response team and the technician get the map, the alerts
/// and the fires; the landowner and the administrator screens come in the next stage.
class HomeShell extends StatefulWidget {
  const HomeShell({super.key});
  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  int tab = 0;
  final focus = MapFocus();
  MapSel? sel;
  Set<String> seenAlerts = {};
  bool primed = false;

  @override
  void dispose() {
    focus.dispose();
    super.dispose();
  }

  void zoom(Json o) {
    final st = Scope.read(context);
    final isFire = o.containsKey('spread') || o.containsKey('rank');
    final p = o['x'] != null ? o : st.byId('nodes', o['node']);
    if (p == null) return;
    setState(() {
      tab = st.role == 'tech' ? 1 : 0;
      sel = isFire ? MapSel('fire', o['id'] as String) : MapSel('node', (o['node'] ?? o['id']) as String);
    });
    focus.go(sel!, Offset((p['x'] as num).toDouble(), (p['y'] as num).toDouble()));
  }

  /// A new alert while the app is open: say so, and offer to open it.
  void watchAlerts(Store st) {
    final open = pendingAlerts(st).where((a) => a['status'] == 'pending').map((a) => a['id'] as String).toSet();
    if (!primed) {
      primed = true;
      seenAlerts = open;
      return;
    }
    final fresh = open.difference(seenAlerts);
    seenAlerts = open;
    if (fresh.isEmpty) return;
    final a = st.byId('alerts', fresh.first)!;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final k = context.tok;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(
          duration: const Duration(seconds: 8),
          content: Row(children: [
            Icon(Icons.warning_amber_rounded, size: 18, color: k.susp),
            const SizedBox(width: 10),
            Expanded(child: Text(alertTitle(a))),
          ]),
          action: SnackBarAction(label: t('m_open'), textColor: k.ink, onPressed: () => openAlert(context, a['id'] as String)),
        ));
    });
  }

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final role = st.role;
    final response = responseRoles.contains(role) || role == 'tech';
    if (response) watchAlerts(st);
    // Waiting on this team: alerts to check, and burn requests to accept or refuse.
    final nAlerts = pendingAlerts(st).where((a) => a['status'] == 'pending').length +
        (st.canAct ? st.list('burns').where((b) => b['status'] == 'declared').length : 0);
    final nFires = activeFires(st).length;

    final tech = role == 'tech';
    final pages = <Widget>[
      if (tech) TechPage(onZoom: zoom),
      if (response) ...[
        _MapPage(focus: focus, sel: sel, onSelect: (s) => setState(() => sel = s), onZoom: zoom),
        AlertsPage(onZoom: zoom),
        FiresPage(onZoom: zoom),
      ] else if (role == 'owner')
        const OwnerPage()
      else if (role == 'admin')
        const AccountsPage()
      else
        _NextStage(role: role),
      const SettingsPage(),
    ];
    final dests = <NavigationDestination>[
      if (tech)
        NavigationDestination(icon: const Icon(Icons.hub_outlined), selectedIcon: const Icon(Icons.hub_rounded), label: t('view_tech')),
      if (response) ...[
        NavigationDestination(icon: const Icon(Icons.map_outlined), selectedIcon: const Icon(Icons.map_rounded), label: t('map')),
        NavigationDestination(
          icon: Badge(isLabelVisible: nAlerts > 0, label: Text('$nAlerts'), backgroundColor: k.susp, child: const Icon(Icons.notifications_none_rounded)),
          selectedIcon: Badge(isLabelVisible: nAlerts > 0, label: Text('$nAlerts'), backgroundColor: k.susp, child: const Icon(Icons.notifications_rounded)),
          label: t('alerts'),
        ),
        NavigationDestination(
          icon: Badge(isLabelVisible: nFires > 0, label: Text('$nFires'), backgroundColor: k.fireFill, child: const Icon(Icons.local_fire_department_outlined)),
          selectedIcon: Badge(isLabelVisible: nFires > 0, label: Text('$nFires'), backgroundColor: k.fireFill, child: const Icon(Icons.local_fire_department_rounded)),
          label: t('m_fires'),
        ),
      ] else
          NavigationDestination(
            icon: Icon(role == 'admin' ? Icons.manage_accounts_outlined : Icons.home_outlined),
            selectedIcon: Icon(role == 'admin' ? Icons.manage_accounts_rounded : Icons.home_rounded),
            label: role == 'admin' ? t('view_accounts') : t('ow_land')),
      NavigationDestination(icon: const Icon(Icons.tune_rounded), label: t('m_more')),
    ];
    if (tab >= pages.length) tab = 0;

    return Scaffold(
      appBar: AppBar(
        titleSpacing: 16,
        title: const Brand(size: 16),
        actions: [
          if (response) Padding(padding: const EdgeInsetsDirectional.only(end: 8), child: LevelTag(overallLevel(st))),
          Padding(padding: const EdgeInsetsDirectional.only(end: 16), child: LinkDot(st.link, mode: st.state?['mode'] as String?)),
        ],
        bottom: PreferredSize(preferredSize: const Size.fromHeight(1), child: Divider(color: k.line, height: 1)),
      ),
      body: IndexedStack(index: tab, children: pages),
      bottomNavigationBar: DecoratedBox(
        decoration: BoxDecoration(border: Border(top: BorderSide(color: k.line))),
        child: NavigationBar(
          selectedIndex: tab,
          onDestinationSelected: (i) => setState(() => tab = i),
          labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
          destinations: dests,
        ),
      ),
    );
  }
}

class _MapPage extends StatelessWidget {
  final MapFocus focus;
  final MapSel? sel;
  final void Function(MapSel?) onSelect;
  final void Function(Json) onZoom;
  const _MapPage({required this.focus, required this.sel, required this.onSelect, required this.onZoom});

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context);
    final w = st.state?['weather'] as Map?;
    return Stack(children: [
      Positioned.fill(child: MapView(focus: focus, sel: sel, onSelect: onSelect)),
      if (w != null)
        PositionedDirectional(
          top: 12, start: 12, end: 12,
          child: Row(children: [
            _Chip(Icons.local_fire_department_outlined, t('dg${w['danger']}'), Tok.night.level((w['danger'] as num).toInt().clamp(0, 3))),
            const SizedBox(width: 8),
            _Chip(Icons.air_rounded, '${w['wind_kmh']} km/h · ${I18n.dir((w['wind_to'] as num) + 180)}', null),
          ]),
        ),
      const PositionedDirectional(bottom: 12, start: 12, child: MapLegend()),
      if (sel != null)
        PositionedDirectional(
          bottom: 12, start: 12, end: 12,
          child: _SelCard(sel: sel!, onClose: () => onSelect(null)),
        ),
    ]);
  }
}

class _Chip extends StatelessWidget {
  final IconData icon;
  final String text;
  final Color? dot;
  const _Chip(this.icon, this.text, this.dot);
  @override
  Widget build(BuildContext context) {
    final k = Tok.night;
    return Flexible(
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
        decoration: BoxDecoration(color: const Color(0xE60D0F0E), borderRadius: BorderRadius.circular(8), border: Border.all(color: k.line2)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Icon(icon, size: 14, color: dot ?? k.ink2),
          const SizedBox(width: 6),
          Flexible(child: Text(text, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 12, color: k.ink))),
        ]),
      ),
    );
  }
}

/// What was tapped on the map, in a card at the bottom.
class _SelCard extends StatelessWidget {
  final MapSel sel;
  final VoidCallback onClose;
  const _SelCard({required this.sel, required this.onClose});

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok, tt = Theme.of(context).textTheme;
    String title = '', sub = '';
    int? level;
    final rows = <(String, String)>[];
    Widget? action;
    switch (sel.kind) {
      case 'node':
        final n = st.byId('nodes', sel.id);
        if (n == null) return const SizedBox.shrink();
        final z = st.byId('zones', n['zone']);
        final quiet = isSilent(n);
        title = '${t('kind_node')} ${n['id']}';
        sub = nm(z?['name']);
        level = quiet ? null : (n['level'] ?? 0) as int;
        rows.addAll([
          (t('battery'), n['battery'] == null ? t('fd_mains') : '${n['battery']} %'),
          (t('m_rssi'), '${n['rssi']} dBm'),
          (t('last_contact'), ago(n['last'] as num)),
        ]);
        if (quiet) rows.insert(0, (t('state_silent'), t('n_silent', {'n': n['id']})));
        final al = pendingAlerts(st).where((a) => a['node'] == n['id']).firstOrNull;
        if (al != null) {
          action = FilledButton(onPressed: () => openAlert(context, al['id'] as String), child: Text(alertTitle(al)));
        }
      case 'zone':
        final z = st.byId('zones', sel.id);
        if (z == null) return const SizedBox.shrink();
        title = nm(z['name']);
        sub = '${z['id']} · ${st.list('nodes').where((n) => n['zone'] == z['id']).length} ${t('sensors_l').toLowerCase()}';
        level = (z['level'] ?? 0) as int;
      case 'hamlet':
        final h = st.byId('hamlets', sel.id);
        if (h == null) return const SizedBox.shrink();
        title = nm(h['name']);
        rows.addAll([(t('homes_l'), '${h['homes']}'), (t('phones_l'), '${h['phones']}')]);
      case 'fire':
        final f = st.byId('fires', sel.id);
        if (f == null) return const SizedBox.shrink();
        title = t('fire_n', {'id': f['id']});
        sub = nm(st.byId('zones', f['zone'])?['name']);
        level = 3;
        rows.add((t('means'), means(f['means'] as Json?)));
        if ((f['homes'] ?? 0) > 0) rows.add((t('homes_l'), '${f['homes']} · ${t('reached_in', {'n': f['arrival']})}'));
      case 'cam':
        final c = st.byId('cameras', sel.id);
        if (c == null) return const SizedBox.shrink();
        title = nm(c['name']);
        sub = t('kind_cam');
        rows.add((t('m_level'), c['sim'] == true ? t('conn_demo') : c['online'] == true ? t('conn_live') : t('conn_lost')));
        action = FilledButton.icon(
          onPressed: () => openCam(context, c['id'] as String),
          icon: const Icon(Icons.videocam_outlined, size: 18),
          label: Text(t('cam_watch')),
        );
    }
    return Material(
      color: k.raise,
      elevation: 0,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14), side: BorderSide(color: k.line2)),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 8, 16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
          Row(children: [
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(title, style: tt.titleMedium),
                if (sub.isNotEmpty) Text(sub, style: TextStyle(fontSize: 13, color: k.ink2)),
              ]),
            ),
            if (level != null) LevelTag(level),
            IconButton(tooltip: t('close'), onPressed: onClose, icon: Icon(Icons.close_rounded, size: 20, color: k.ink2)),
          ]),
          if (rows.isNotEmpty) const SizedBox(height: 8),
          for (final r in rows)
            Padding(
              padding: const EdgeInsetsDirectional.only(end: 8, top: 4),
              child: Row(children: [
                Expanded(child: Text(r.$1, style: TextStyle(fontSize: 13, color: k.ink3))),
                Text(r.$2, style: TextStyle(fontSize: 13, color: k.ink, fontFeatures: const [FontFeature.tabularFigures()])),
              ]),
            ),
          if (action != null) ...[const SizedBox(height: 12), Padding(padding: const EdgeInsetsDirectional.only(end: 8), child: action)],
        ]),
      ),
    );
  }
}

class _NextStage extends StatelessWidget {
  final String role;
  const _NextStage({required this.role});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    return ListView(padding: const EdgeInsets.all(16), children: [
      SectionHead((st.user?['name'] ?? '').toString()),
      Panel(
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Icon(Icons.construction_rounded, size: 20, color: k.ink2),
          const SizedBox(width: 12),
          Expanded(child: Text(t('m_next_step'), style: TextStyle(color: k.ink2))),
        ]),
      ),
    ]);
  }
}
