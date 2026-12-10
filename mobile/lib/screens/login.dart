import 'dart:async';
import 'package:flutter/material.dart';
import '../i18n.dart';
import '../main.dart';
import '../theme.dart';
import '../widgets.dart';
import 'connect.dart';

/// The sign-in frame: the map's satellite image, darkened, behind one card with crop marks.
class AuthFrame extends StatelessWidget {
  final List<Widget> children;
  const AuthFrame({super.key, required this.children});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return Scaffold(
      body: Stack(fit: StackFit.expand, children: [
        Image.asset('assets/map/bargou.jpg', fit: BoxFit.cover, alignment: const Alignment(.1, -.2)),
        DecoratedBox(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter, end: Alignment.bottomCenter,
              colors: [k.page.withOpacity(k.dark ? .55 : .35), k.page.withOpacity(k.dark ? .92 : .86)],
            ),
          ),
        ),
        SafeArea(
          child: Center(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(20),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 420),
                child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                  const Row(children: [Brand(), Spacer(), LangPicker()]),
                  const SizedBox(height: 24),
                  CropMarks(
                    color: k.line3,
                    child: Container(
                      padding: const EdgeInsets.all(24),
                      decoration: BoxDecoration(
                        color: k.raise.withOpacity(k.dark ? .94 : .96),
                        border: Border.all(color: k.line2),
                      ),
                      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: children),
                    ),
                  ),
                ]),
              ),
            ),
          ),
        ),
      ]),
    );
  }
}

class LangPicker extends StatelessWidget {
  const LangPicker({super.key});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    return PopupMenuButton<String>(
      tooltip: t('m_language'),
      initialValue: st.lang,
      color: k.raise,
      onSelected: st.setLang,
      itemBuilder: (_) => [for (final l in I18n.langs) PopupMenuItem(value: l, child: Text(I18n.label[l]!))],
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
        decoration: BoxDecoration(color: k.raise.withOpacity(.8), borderRadius: BorderRadius.circular(8), border: Border.all(color: k.line2)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Icon(Icons.translate_rounded, size: 16, color: k.ink2),
          const SizedBox(width: 6),
          Text(I18n.label[st.lang]!, style: TextStyle(fontSize: 13, color: k.ink)),
        ]),
      ),
    );
  }
}

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});
  @override
  State<LoginScreen> createState() => _LoginState();
}

class _LoginState extends State<LoginScreen> {
  final u = TextEditingController(), p = TextEditingController();
  final pf = FocusNode();
  bool busy = false, show = false;
  String? err;           // empty | bad | offline | disabled
  int lockUntil = 0;
  Timer? tick;

  int get lockLeft => ((lockUntil - DateTime.now().millisecondsSinceEpoch) / 1000).ceil();

  @override
  void dispose() {
    tick?.cancel();
    super.dispose();
  }

  void go() {
    if (busy || lockLeft > 0) return;
    final user = u.text.trim().toLowerCase(), pass = p.text;
    if (user.isEmpty || pass.isEmpty) {
      setState(() => err = 'empty');
      return;
    }
    setState(() {
      busy = true;
      err = null;
    });
    Scope.read(context).login(user, pass, (r) {
      if (!mounted) return;
      setState(() {
        busy = false;
        if (r['ok'] == true) return;
        p.clear();
        if (r['locked'] != null) {
          lockUntil = DateTime.now().millisecondsSinceEpoch + ((r['locked'] as num) * 1000).toInt();
          tick?.cancel();
          tick = Timer.periodic(const Duration(seconds: 1), (_) {
            if (!mounted) return;
            setState(() {});
            if (lockLeft <= 0) tick?.cancel();
          });
        } else if (r['offline'] == true) {
          err = 'offline';
        } else if (r['disabled'] == true) {
          err = 'disabled';
        } else {
          err = 'bad';
        }
      });
      pf.requestFocus();
    });
  }

  @override
  Widget build(BuildContext context) {
    final k = context.tok, st = Scope.of(context);
    final lock = lockLeft > 0;
    final msg = lock
        ? t('login_locked', {'n': lockLeft})
        : err != null
            ? t('login_$err')
            : st.signedOut == 'expired'
                ? t('login_expired')
                : st.signedOut == 'out'
                    ? t('login_out')
                    : null;
    final bad = lock || err != null || st.signedOut == 'expired';
    return AuthFrame(children: [
      Text(t('login_title'), style: Theme.of(context).textTheme.titleLarge),
      const SizedBox(height: 4),
      Text(t('login_sub'), style: TextStyle(color: k.ink2)),
      const SizedBox(height: 20),
      TextField(
        controller: u,
        autocorrect: false,
        enableSuggestions: false,
        textInputAction: TextInputAction.next,
        autofillHints: const [AutofillHints.username],
        decoration: InputDecoration(labelText: t('f_user'), prefixIcon: Icon(Icons.person_outline_rounded, size: 20, color: k.ink3)),
        onSubmitted: (_) => pf.requestFocus(),
      ),
      const SizedBox(height: 12),
      TextField(
        controller: p,
        focusNode: pf,
        obscureText: !show,
        autofillHints: const [AutofillHints.password],
        decoration: InputDecoration(
          labelText: t('f_pass'),
          prefixIcon: Icon(Icons.lock_outline_rounded, size: 20, color: k.ink3),
          suffixIcon: IconButton(
            tooltip: show ? t('hide_pass') : t('show_pass'),
            icon: Icon(show ? Icons.visibility_off_outlined : Icons.visibility_outlined, size: 20, color: k.ink3),
            onPressed: () => setState(() => show = !show),
          ),
        ),
        onSubmitted: (_) => go(),
      ),
      AnimatedSize(
        duration: const Duration(milliseconds: 180),
        child: msg == null
            ? const SizedBox(height: 16)
            : Padding(
                padding: const EdgeInsets.symmetric(vertical: 12),
                child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Icon(bad ? Icons.error_outline_rounded : Icons.info_outline_rounded, size: 18, color: bad ? k.fire : k.ink2),
                  const SizedBox(width: 8),
                  Expanded(child: Text(msg, style: TextStyle(color: bad ? k.fireInk : k.ink2, fontSize: 13))),
                ]),
              ),
      ),
      FilledButton(
        onPressed: busy || lock ? null : go,
        child: busy
            ? Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: k.ink3)),
                const SizedBox(width: 10),
                Text(t('login_wait')),
              ])
            : Text(t('login_go')),
      ),
      const SizedBox(height: 8),
      TextButton(
        onPressed: () => showDialog(
          context: context,
          builder: (c) => AlertDialog(
            backgroundColor: k.raise,
            title: Text(t('forgot')),
            content: Text(t('forgot_txt')),
            actions: [TextButton(onPressed: () => Navigator.pop(c), child: Text(t('close')))],
          ),
        ),
        child: Text(t('forgot')),
      ),
      const SizedBox(height: 8),
      Divider(color: k.line),
      const SizedBox(height: 8),
      Text(t('login_note'), style: Theme.of(context).textTheme.bodySmall),
      const SizedBox(height: 4),
      const NodeLine(),
    ]);
  }
}
