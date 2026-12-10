import 'package:flutter/material.dart';
import '../i18n.dart';
import '../main.dart';
import '../theme.dart';
import '../widgets.dart';
import 'login.dart' show AuthFrame;

const minPass = 8;

/// A password change: forced after a temporary password (first), or from the settings.
class PasswordScreen extends StatefulWidget {
  final bool first;
  const PasswordScreen({super.key, this.first = false});
  @override
  State<PasswordScreen> createState() => _PasswordState();
}

class _PasswordState extends State<PasswordScreen> {
  final old = TextEditingController(), n1 = TextEditingController(), n2 = TextEditingController();
  bool busy = false;
  String? err;

  void save() {
    if (busy) return;
    final e = !widget.first && old.text.isEmpty
        ? 'old_empty'
        : n1.text.length < minPass
            ? 'too_short'
            : n1.text != n2.text
                ? 'mismatch'
                : null;
    if (e != null) {
      setState(() => err = e);
      return;
    }
    setState(() {
      busy = true;
      err = null;
    });
    final st = Scope.read(context);
    st.request({'type': 'password_change', 'old': widget.first ? null : old.text, 'new': n1.text}, (r) {
      if (!mounted) return;
      setState(() => busy = false);
      if (r['ok'] != true) {
        setState(() => err = (r['error'] ?? 'denied').toString());
        return;
      }
      toast(context, t('pw_done'));
      st.passwordChanged();
      if (!widget.first) Navigator.of(context).maybePop();
    });
  }

  List<Widget> fields() {
    final k = context.tok;
    return [
      if (!widget.first) ...[
        TextField(controller: old, obscureText: true, decoration: InputDecoration(labelText: t('pw_old'))),
        const SizedBox(height: 12),
      ],
      TextField(controller: n1, obscureText: true, decoration: InputDecoration(labelText: t('pw_new'))),
      const SizedBox(height: 12),
      TextField(controller: n2, obscureText: true, decoration: InputDecoration(labelText: t('pw_new2')), onSubmitted: (_) => save()),
      const SizedBox(height: 8),
      Text(err != null ? t('pw_err_$err', {'n': minPass}) : t('pw_rule', {'n': minPass}),
          style: TextStyle(fontSize: 13, color: err != null ? k.fireInk : k.ink3)),
      const SizedBox(height: 16),
      FilledButton(onPressed: busy ? null : save, child: Text(t('pw_save'))),
    ];
  }

  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    if (widget.first) {
      return AuthFrame(children: [
        Text(t('pw_first'), style: Theme.of(context).textTheme.titleLarge),
        const SizedBox(height: 4),
        Text(t('pw_first_sub'), style: TextStyle(color: k.ink2)),
        const SizedBox(height: 20),
        ...fields(),
        const SizedBox(height: 8),
        TextButton(onPressed: Scope.read(context).logout, child: Text(t('logout'))),
      ]);
    }
    return Scaffold(
      appBar: AppBar(title: Text(t('pw_change'))),
      body: ListView(padding: const EdgeInsets.all(20), children: fields()),
    );
  }
}
