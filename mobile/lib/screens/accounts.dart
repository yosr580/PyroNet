import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../i18n.dart';
import '../main.dart';
import '../store.dart';
import '../theme.dart';
import '../widgets.dart';
import 'alerts.dart' show userName;
import 'owner.dart' show showForm, FormFrame, Hint, fmtHa;

/// Account administration: create, change, disable and reset accounts, and assign parcels to landowners.
/// The node keeps a salted hash of each password; a forgotten one is replaced by a temporary one, shown once.
const roleList = ['civil', 'ranger', 'municipal', 'tech', 'owner', 'admin'];

String when(num ts) {
  final d = DateTime.fromMillisecondsSinceEpoch(ts.toInt()), now = DateTime.now(), y = now.subtract(const Duration(days: 1));
  bool same(DateTime a, DateTime b) => a.year == b.year && a.month == b.month && a.day == b.day;
  if (same(d, now)) return t('day_today', {'t': hm(ts)});
  if (same(d, y)) return t('day_yest', {'t': hm(ts)});
  return '${pad2(d.day)}/${pad2(d.month)}${d.year != now.year ? '/${d.year}' : ''} ${hm(ts)}';
}

class AccountsPage extends StatefulWidget {
  const AccountsPage({super.key});
  @override
  State<AccountsPage> createState() => _AccountsPageState();
}

class _AccountsPageState extends State<AccountsPage> {
  String? armed;

  void arm(String key) {
    setState(() => armed = key);
    Future.delayed(const Duration(seconds: 5), () {
      if (mounted && armed == key) setState(() => armed = null);
    });
  }

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final list = [...st.list('accounts')]..sort((a, b) {
        final d = (a['disabled'] == true ? 1 : 0) - (b['disabled'] == true ? 1 : 0);
        if (d != 0) return d;
        final r = roleList.indexOf(a['role'] as String) - roleList.indexOf(b['role'] as String);
        return r != 0 ? r : (a['name'] as String).compareTo(b['name'] as String);
      });
    final active = list.where((a) => a['disabled'] != true).length;
    final must = list.where((a) => a['must_change'] == true && a['disabled'] != true).length;
    final parcels = st.list('parcels');
    final log = st.list('audit').take(60).toList();

    Widget stat(String label, int v, Color c) => Expanded(
          child: Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(color: k.bg1, borderRadius: BorderRadius.circular(12), border: Border.all(color: k.line)),
            // Equal heights, figures on one baseline, whatever length the label is.
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
              Text(label, maxLines: 2, style: TextStyle(fontSize: 12, color: k.ink3)),
              const SizedBox(height: 4),
              Text('$v', style: TextStyle(fontFamily: mono, fontSize: 22, fontWeight: FontWeight.w500, color: c)),
            ]),
          ),
        );

    return ListView(padding: const EdgeInsets.fromLTRB(16, 12, 16, 24), children: [
      IntrinsicHeight(
        child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          stat(t('ac_active'), active, k.ink),
          const SizedBox(width: 8),
          stat(t('ac_must'), must, must > 0 ? k.watch : k.ink),
          const SizedBox(width: 8),
          stat(t('ac_off'), list.length - active, k.ink),
        ]),
      ),
      const SizedBox(height: 16),
      Row(children: [
        Expanded(child: SectionHead(t('ac_title'), trailing: '${list.length}')),
        const SizedBox(width: 12),
        FilledButton.icon(
          style: FilledButton.styleFrom(minimumSize: const Size(40, 40), padding: const EdgeInsets.symmetric(horizontal: 14)),
          onPressed: () => showForm(context, const UserForm()),
          icon: const Icon(Icons.person_add_alt_outlined, size: 18),
          label: Text(t('ac_new')),
        ),
      ]),
      const SizedBox(height: 4),
      for (final a in list) ...[_AccountCard(a, armed: armed, onArm: arm, onDone: () => setState(() => armed = null)), const SizedBox(height: 8)],
      Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Icon(Icons.key_rounded, size: 16, color: k.ink3),
        const SizedBox(width: 8),
        Expanded(child: Text(t('ac_forgot'), style: TextStyle(fontSize: 12, color: k.ink3))),
      ]),
      const SizedBox(height: 20),
      SectionHead(t('ac_cadastre'), trailing: '${parcels.length}'),
      Panel(
        padding: EdgeInsets.zero,
        child: Column(children: [
          for (var i = 0; i < parcels.length; i++) ...[
            if (i > 0) Divider(color: k.line, indent: 16, endIndent: 16),
            () {
              final p = parcels[i], z = st.byId('zones', p['zone']), o = st.byId('accounts', p['owner']);
              return Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                child: Row(children: [
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(nm(p['name']), style: const TextStyle(fontWeight: FontWeight.w500)),
                      Text('${p['id']} · ${t('use_${p['use']}')} · ${t('ha', {'n': fmtHa(p['ha'])})}${z != null ? ' · ${z['id']}' : ''}',
                          style: TextStyle(fontSize: 12, color: k.ink3)),
                    ]),
                  ),
                  Text(o != null ? o['name'] as String : t('ac_no_owner'), style: TextStyle(fontSize: 13, color: o != null ? k.ink : k.ink3)),
                ]),
              );
            }(),
          ],
        ]),
      ),
      Hint(t('ac_cadastre_note')),
      const SizedBox(height: 20),
      SectionHead(t('ac_log'), trailing: '${st.list('audit').length}'),
      if (log.isEmpty)
        Empty(Icons.check_rounded, t('audit_empty'))
      else
        Panel(
          padding: EdgeInsets.zero,
          child: Column(children: [
            for (var i = 0; i < log.length; i++) ...[
              if (i > 0) Divider(color: k.line, indent: 16, endIndent: 16),
              () {
                final e = log[i];
                final args = <String, Object?>{...((e['args'] as Map?) ?? const {}).cast<String, Object?>()};
                final warn = e['act'] == 'a_locked';
                return Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                  child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    SizedBox(width: 96, child: Text(when(e['ts'] as num), style: TextStyle(fontSize: 12, color: k.ink3))),
                    Expanded(
                      child: Text.rich(
                          TextSpan(children: [
                            TextSpan(text: userName(st, e['user']), style: const TextStyle(fontWeight: FontWeight.w500)),
                            TextSpan(text: ' ${t(e['act'] as String, args)}', style: TextStyle(color: warn ? k.watch : k.ink2)),
                          ]),
                          style: const TextStyle(fontSize: 13)),
                    ),
                  ]),
                );
              }(),
            ],
          ]),
        ),
    ]);
  }
}

class _AccountCard extends StatelessWidget {
  final Json a;
  final String? armed;
  final void Function(String) onArm;
  final VoidCallback onDone;
  const _AccountCard(this.a, {required this.armed, required this.onArm, required this.onDone});

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final self = a['id'] == st.user?['id'];
    final off = a['disabled'] == true;
    final status = off
        ? 'off'
        : a['must_change'] == true
            ? 'must'
            : 'ok';
    final mine = st.list('parcels').where((p) => p['owner'] == a['id']).toList();
    final resetOn = armed == 'reset:${a['id']}', offOn = armed == 'off:${a['id']}';
    final seen = a['online'] == true
        ? t('ac_online')
        : (a['last_seen'] ?? a['last_login']) != null
            ? (DateTime.now().millisecondsSinceEpoch - ((a['last_seen'] ?? a['last_login']) as num) < 3600e3
                ? ago((a['last_seen'] ?? a['last_login']) as num)
                : when((a['last_seen'] ?? a['last_login']) as num))
            : t('ac_never');
    final sc = status == 'ok'
        ? k.calm
        : status == 'must'
            ? k.watch
            : k.ink3;

    Widget small(String label, IconData ic, VoidCallback f, {bool danger = false}) => OutlinedButton.icon(
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(40, 36),
            padding: const EdgeInsets.symmetric(horizontal: 10),
            foregroundColor: danger ? Colors.white : k.ink2,
            backgroundColor: danger ? k.fireFill : null,
            side: BorderSide(color: danger ? k.fireFill : k.line2),
            textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w500),
          ),
          onPressed: f,
          icon: Icon(ic, size: 16),
          label: Text(label),
        );

    return Opacity(
      opacity: off ? .6 : 1,
      child: Panel(
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            CircleAvatar(
              radius: 18,
              backgroundColor: k.bg3,
              child: Text((a['name'] as String).characters.first.toUpperCase(), style: TextStyle(color: k.ink, fontWeight: FontWeight.w500)),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text.rich(TextSpan(children: [
                  TextSpan(text: a['name'] as String, style: const TextStyle(fontWeight: FontWeight.w500)),
                  if (self) TextSpan(text: ' ${t('ac_you')}', style: TextStyle(color: k.ink3)),
                ])),
                Text(a['username'] as String, textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, fontSize: 12, color: k.ink3)),
                const SizedBox(height: 4),
                Text('${t('org_${a['role']}')} · $seen', style: TextStyle(fontSize: 12, color: a['online'] == true ? k.calm : k.ink2)),
                if (a['role'] == 'owner')
                  Text(mine.isEmpty ? t('ac_no_parcel') : mine.map((p) => nm(p['name'])).join(', '), style: TextStyle(fontSize: 12, color: k.ink3)),
              ]),
            ),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
              decoration: BoxDecoration(borderRadius: BorderRadius.circular(6), border: Border.all(color: sc.withOpacity(.4))),
              child: Text(t('ac_st_$status'), style: TextStyle(fontSize: 11, color: sc)),
            ),
          ]),
          const SizedBox(height: 12),
          Wrap(spacing: 8, runSpacing: 8, children: [
            small(t('ac_edit'), Icons.edit_outlined, () => showForm(context, UserForm(id: a['id'] as String))),
            small(t(resetOn ? 'ac_reset_sure' : 'ac_reset'), Icons.key_rounded, danger: resetOn, () {
              if (!resetOn) return onArm('reset:${a['id']}');
              onDone();
              st.request({'type': 'user_reset', 'user': a['id']}, (r) {
                if (r['ok'] == true && context.mounted) showTemp(context, r, created: false);
              });
            }),
            if (!self)
              small(
                  t(off
                      ? 'ac_on'
                      : offOn
                          ? 'ac_off_sure'
                          : 'ac_off_do'),
                  off ? Icons.check_rounded : Icons.block_rounded,
                  danger: offOn, () {
                if (!off && !offOn) return onArm('off:${a['id']}');
                onDone();
                st.request({'type': 'user_update', 'user': a['id'], 'disabled': !off}, (r) {
                  if (r['ok'] == true && context.mounted) toast(context, t(off ? 'ac_on_done' : 'ac_off_done', {'u': a['name']}));
                });
              }),
          ]),
        ]),
      ),
    );
  }
}

/// A temporary password, shown once.
void showTemp(BuildContext context, Json r, {required bool created}) {
  final k = context.tok;
  showDialog(
    context: context,
    barrierDismissible: false,
    builder: (c) => AlertDialog(
      backgroundColor: k.raise,
      title: Text(t(created ? 'tp_created' : 'tp_title')),
      content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Text(t('tp_for', {'u': r['name']}), style: TextStyle(color: k.ink2)),
        Text('${r['username']}', textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, color: k.ink2)),
        const SizedBox(height: 16),
        Container(
          padding: const EdgeInsets.symmetric(vertical: 16),
          decoration: BoxDecoration(color: k.bg2, borderRadius: BorderRadius.circular(10), border: Border.all(color: k.line2)),
          child: SelectableText('${r['password']}',
              textAlign: TextAlign.center, textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, fontSize: 22, letterSpacing: 1, color: k.ink)),
        ),
        const SizedBox(height: 12),
        Text(t('tp_note'), style: TextStyle(fontSize: 12, color: k.ink3)),
      ]),
      actions: [
        TextButton.icon(
          onPressed: () {
            Clipboard.setData(ClipboardData(text: '${r['password']}'));
            toast(c, t('tp_copied'));
          },
          icon: const Icon(Icons.copy_rounded, size: 18),
          label: Text(t('tp_copy')),
        ),
        FilledButton(onPressed: () => Navigator.pop(c), child: Text(t('tp_done'))),
      ],
    ),
  );
}

class UserForm extends StatefulWidget {
  final String? id;
  const UserForm({super.key, this.id});
  @override
  State<UserForm> createState() => _UserFormState();
}

class _UserFormState extends State<UserForm> {
  late final TextEditingController name, user;
  late String role;
  late Set<String> parcels;
  bool busy = false;
  String? error;

  @override
  void initState() {
    super.initState();
    final st = Scope.read(context);
    final a = widget.id == null ? null : st.byId('accounts', widget.id);
    name = TextEditingController(text: (a?['name'] ?? '') as String);
    user = TextEditingController();
    role = (a?['role'] ?? 'ranger') as String;
    parcels = {
      for (final p in st.list('parcels'))
        if (a != null && p['owner'] == a['id']) p['id'] as String
    };
  }

  void save() {
    final st = Scope.read(context);
    final n = name.text.trim(), u = user.text.trim().toLowerCase();
    String? e = n.isEmpty ? 'name_empty' : null;
    if (e == null && widget.id == null && !RegExp(r'^[a-z0-9][a-z0-9._-]{2,31}$').hasMatch(u)) e = 'username_bad';
    if (e != null) return setState(() => error = e);
    setState(() {
      busy = true;
      error = null;
    });
    final ids = role == 'owner' ? parcels.toList() : <String>[];
    final self = widget.id == st.user?['id'];
    final Json action = widget.id != null
        ? {'type': 'user_update', 'user': widget.id, 'name': n, 'parcels': ids, if (!self) 'role': role}
        : {
            'type': 'user_create',
            'user': {'username': u, 'name': n, 'role': role, 'parcels': ids}
          };
    final nav = Navigator.of(context);
    st.request(action, (r) {
      if (!mounted) return;
      if (r['ok'] != true) {
        setState(() {
          busy = false;
          error = (r['error'] ?? 'denied') as String;
        });
        return;
      }
      nav.pop();
      if (widget.id == null) {
        showTemp(context, r, created: true);
      } else {
        toast(context, t('ac_saved'));
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final a = widget.id == null ? null : st.byId('accounts', widget.id);
    final self = a != null && a['id'] == st.user?['id'];
    return FormFrame(
      title: a != null ? t('ac_edit_t', {'u': a['name']}) : t('ac_new'),
      go: t(a != null ? 'ac_save' : 'ac_create'),
      busy: busy,
      error: error == null ? null : t('ac_err_$error'),
      onGo: save,
      children: [
        TextField(controller: name, decoration: InputDecoration(labelText: t('ac_name'))),
        const SizedBox(height: 12),
        if (a != null)
          InputDecorator(
            decoration: InputDecoration(labelText: t('f_user')),
            child: Text(a['username'] as String, textDirection: TextDirection.ltr, style: const TextStyle(fontFamily: mono)),
          )
        else
          TextField(
            controller: user,
            autocorrect: false,
            enableSuggestions: false,
            textDirection: TextDirection.ltr,
            style: const TextStyle(fontFamily: mono),
            decoration: InputDecoration(labelText: t('f_user'), hintText: 'prenom.n'),
          ),
        const SizedBox(height: 12),
        DropdownButtonFormField<String>(
          value: role,
          decoration: InputDecoration(labelText: t('ac_role')),
          dropdownColor: k.raise,
          items: [for (final r in roleList) DropdownMenuItem(value: r, child: Text(t('org_$r')))],
          onChanged: self ? null : (v) => setState(() => role = v ?? role),
        ),
        Hint(self ? t('ac_admin_self') : t('ac_role_note')),
        if (role == 'owner') ...[
          const SizedBox(height: 12),
          Text(t('ow_parcels'), style: TextStyle(fontSize: 13, fontWeight: FontWeight.w500, color: k.ink2)),
          for (final p in st.list('parcels'))
            () {
              final other = p['owner'] != null && p['owner'] != a?['id'];
              final o = other ? st.byId('accounts', p['owner']) : null;
              return CheckboxListTile(
                value: parcels.contains(p['id']),
                onChanged: other ? null : (v) => setState(() => v == true ? parcels.add(p['id'] as String) : parcels.remove(p['id'])),
                activeColor: k.ink,
                checkColor: k.page,
                dense: true,
                contentPadding: EdgeInsets.zero,
                controlAffinity: ListTileControlAffinity.leading,
                title: Text(nm(p['name'])),
                subtitle: Text('${p['id']} · ${t('ha', {'n': fmtHa(p['ha'])})} · ${p['zone']}${o != null ? ' · ${t('ac_owned_by', {'u': o['name']})}' : ''}',
                    style: TextStyle(fontSize: 12, color: k.ink3)),
              );
            }(),
        ],
        if (a == null) Hint(t('ac_new_note')),
      ],
    );
  }
}
