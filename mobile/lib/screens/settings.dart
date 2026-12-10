import 'package:flutter/material.dart';
import '../i18n.dart';
import '../main.dart';
import '../theme.dart';
import '../widgets.dart';
import 'password.dart';

class SettingsPage extends StatelessWidget {
  const SettingsPage({super.key});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final u = st.user ?? const {};
    final role = (u['role'] ?? '') as String;
    Widget group(String title, List<Widget> rows) => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          SectionHead(title),
          Panel(
            padding: EdgeInsets.zero,
            child: Column(children: [
              for (var i = 0; i < rows.length; i++) ...[if (i > 0) Divider(color: k.line, indent: 16, endIndent: 16), rows[i]],
            ]),
          ),
          const SizedBox(height: 16),
        ]);

    return ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 24), children: [
      group(t('m_account'), [
        ListTile(
          leading: CircleAvatar(
            radius: 18,
            backgroundColor: k.bg3,
            child: Text(((u['name'] ?? '?') as String).characters.first.toUpperCase(), style: TextStyle(color: k.ink, fontWeight: FontWeight.w500)),
          ),
          title: Text((u['name'] ?? '') as String),
          subtitle: Text(t('org_$role') == 'org_$role' ? role : t('org_$role'), style: TextStyle(color: k.ink3)),
        ),
        ListTile(
          leading: const Icon(Icons.key_rounded, size: 20),
          title: Text(t('pw_change')),
          trailing: Icon(I18n.rtl ? Icons.chevron_left_rounded : Icons.chevron_right_rounded, color: k.ink3),
          onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const PasswordScreen())),
        ),
        ListTile(
          leading: Icon(Icons.logout_rounded, size: 20, color: k.fire),
          title: Text(t('logout'), style: TextStyle(color: k.fireInk)),
          onTap: st.logout,
        ),
      ]),
      group(t('m_language'), [
        for (final l in I18n.langs)
          RadioListTile<String>(
            value: l,
            groupValue: st.lang,
            onChanged: (v) => st.setLang(v!),
            activeColor: k.ink,
            title: Text(I18n.label[l]!),
          ),
      ]),
      group(t('m_theme'), [
        for (final (v, label) in [('system', t('m_theme_system')), ('light', t('theme_light')), ('dark', t('theme_dark'))])
          RadioListTile<String>(value: v, groupValue: st.theme, onChanged: (x) => st.setTheme(x!), activeColor: k.ink, title: Text(label)),
      ]),
      group(t('m_node'), [
        const Padding(padding: EdgeInsets.fromLTRB(16, 8, 8, 8), child: _Node()),
      ]),
    ]);
  }
}

class _Node extends StatelessWidget {
  const _Node();
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    return Row(children: [
      Expanded(
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          LinkDot(st.link, mode: st.state?['mode'] as String?),
          const SizedBox(height: 4),
          Text(st.node ?? '', textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, fontSize: 13, color: k.ink2)),
        ]),
      ),
      const SizedBox(width: 8),
      TextButton(onPressed: st.forgetNode, child: Text(t('m_node_change'))),
    ]);
  }
}
