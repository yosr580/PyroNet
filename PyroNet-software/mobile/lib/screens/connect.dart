import 'package:flutter/material.dart';
import '../i18n.dart';
import '../main.dart';
import '../theme.dart';
import '../widgets.dart';
import 'login.dart' show AuthFrame;

/// First start: where the central node is on the local network.
class ConnectScreen extends StatefulWidget {
  const ConnectScreen({super.key});
  @override
  State<ConnectScreen> createState() => _ConnectState();
}

class _ConnectState extends State<ConnectScreen> {
  final c = TextEditingController(text: '192.168.4.1:8000');
  String? err;

  void go() {
    var s = c.text.trim().replaceFirst(RegExp(r'^(https?|wss?)://'), '').replaceAll(RegExp(r'/.*$'), '');
    final port = RegExp(r':(\d+)$').firstMatch(s)?.group(1);
    if (!RegExp(r'^[\w.\-]+(:\d{1,5})?$').hasMatch(s) || (port != null && (int.parse(port) < 1 || int.parse(port) > 65535))) {
      setState(() => err = t('m_node_bad'));
      return;
    }
    if (!s.contains(':')) s = '$s:8000';
    Scope.read(context).setNode(s);
  }

  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return AuthFrame(children: [
      Text(t('m_node'), style: Theme.of(context).textTheme.titleLarge),
      const SizedBox(height: 4),
      Text(t('m_node_sub'), style: TextStyle(color: k.ink2)),
      const SizedBox(height: 20),
      TextField(
        controller: c,
        keyboardType: TextInputType.url,
        autocorrect: false,
        textDirection: TextDirection.ltr,
        style: const TextStyle(fontFamily: mono),
        decoration: InputDecoration(labelText: t('m_node'), hintText: t('m_node_hint'), errorText: err),
        onSubmitted: (_) => go(),
      ),
      const SizedBox(height: 16),
      FilledButton(onPressed: go, child: Text(t('m_node_go'))),
      const SizedBox(height: 16),
      Text(t('login_note'), style: Theme.of(context).textTheme.bodySmall),
    ]);
  }
}

class NodeLine extends StatelessWidget {
  const NodeLine({super.key});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    return Row(children: [
      LinkDot(st.link, mode: st.state?['mode'] as String?),
      const SizedBox(width: 8),
      Expanded(child: Text(st.node ?? '', textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, fontSize: 12, color: k.ink3))),
      TextButton(onPressed: st.forgetNode, child: Text(t('m_node_change'))),
    ]);
  }
}
