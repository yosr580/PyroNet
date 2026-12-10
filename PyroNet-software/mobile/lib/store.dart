import 'dart:async';
import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

typedef Json = Map<String, dynamic>;
typedef Reply = void Function(Json r);

enum Link { none, connecting, live, lost }

/// The phone's copy of the node: one WebSocket on /ws, the same messages as the web dashboard.
///   out: login, resume, logout, and actions carrying the session token and a request number
///   in:  session, login_failed, auth_required, snapshot, upsert, remove, set, reply, denied
class Store extends ChangeNotifier {
  final SharedPreferences prefs;
  Store(this.prefs) {
    node = prefs.getString('wt.node');
    final s = prefs.getString('wt.session');
    if (s != null) {
      try {
        session = jsonDecode(s) as Json;
      } catch (_) {}
    }
    lang = prefs.getString('wt.lang') ?? 'fr';
    theme = prefs.getString('wt.theme') ?? 'system';
  }

  String? node;           // host:port
  Json? session;          // {token, exp, user}
  Json? state;            // the node's view for this account
  Link link = Link.none;
  String lang = 'fr';
  String theme = 'system'; // system | light | dark
  String? signedOut;      // why the sign-in screen shows: expired | out

  WebSocketChannel? _ch;
  StreamSubscription? _sub;
  Timer? _retry;
  int _req = 0, _tries = 0;
  final _replies = <int, Reply>{};
  Reply? _auth;

  Json? get user => session?['user'] as Json?;
  String get role => (user?['role'] ?? '') as String;
  bool get canAct => const {'civil', 'ranger', 'municipal'}.contains(role);
  bool get mustChange => user?['must_change'] == true;

  List<Json> list(String k) => ((state?[k] as List?) ?? const []).cast<Json>();
  Json? byId(String k, Object? id) {
    if (id == null) return null;
    for (final x in list(k)) {
      if (x['id'] == id) return x;
    }
    return null;
  }

  // ---------- settings ----------
  void setLang(String l) {
    lang = l;
    prefs.setString('wt.lang', l);
    notifyListeners();
  }

  void setTheme(String th) {
    theme = th;
    prefs.setString('wt.theme', th);
    notifyListeners();
  }

  Future<void> setNode(String addr) async {
    node = addr;
    await prefs.setString('wt.node', addr);
    _drop();
    session = null;
    state = null;
    await prefs.remove('wt.session');
    connect();
  }

  Future<void> forgetNode() async {
    _drop();
    node = null;
    state = null;
    session = null;
    link = Link.none;
    await prefs.remove('wt.node');
    await prefs.remove('wt.session');
    notifyListeners();
  }

  // ---------- the socket ----------
  void connect() {
    if (node == null) return;
    _drop();
    link = _tries == 0 ? Link.connecting : Link.lost;
    notifyListeners();
    final ch = WebSocketChannel.connect(Uri.parse('ws://$node/ws'));
    _ch = ch;
    ch.ready.then((_) {
      if (_ch != ch) return;
      _tries = 0;
      link = Link.live;
      final tk = session?['token'];
      if (tk != null) _send({'type': 'resume', 'token': tk});
      notifyListeners();
    }, onError: (_) => _lost(ch));
    _sub = ch.stream.listen((raw) {
      try {
        _on(jsonDecode(raw as String) as Json);
      } catch (e) {
        debugPrint('bad message: $e');
      }
    }, onDone: () => _lost(ch), onError: (_) => _lost(ch));
  }

  void _drop() {
    _retry?.cancel();
    _sub?.cancel();
    _ch?.sink.close();
    _ch = null;
  }

  void _lost(WebSocketChannel ch) {
    if (_ch != ch) return;
    _ch = null;
    link = Link.lost;
    for (final r in _replies.values) {
      r({'ok': false, 'error': 'offline'});
    }
    _replies.clear();
    _auth?.call({'offline': true});
    _auth = null;
    notifyListeners();
    _tries++;
    _retry = Timer(Duration(milliseconds: (1000 * (1 << (_tries - 1).clamp(0, 4))).clamp(1000, 15000)), connect);
  }

  /// Back from the background: reconnect at once instead of waiting for the timer.
  void wake() {
    if (node != null && link != Link.live) {
      _tries = 0;
      connect();
    }
  }

  void _send(Json m) => _ch?.sink.add(jsonEncode(m));

  @visibleForTesting
  void handle(Json m) => _on(m);

  void _on(Json m) {
    switch (m['type']) {
      case 'session':
        final had = session?['token'];
        session = {'token': m['token'], 'exp': m['exp'], 'user': m['user']};
        prefs.setString('wt.session', jsonEncode(session));
        signedOut = null;
        if (had != m['token']) state = null;
        _auth?.call({'ok': true});
        _auth = null;
      case 'login_failed':
        _auth?.call(m);
        _auth = null;
      case 'auth_required':
        if (session != null) signedOut = 'expired';
        _clearSession();
      case 'snapshot':
        state = (m['state'] as Json?) ?? {};
      case 'upsert':
        final k = m['coll'] as String, it = m['item'] as Json;
        final l = List<dynamic>.from((state?[k] as List?) ?? const []);
        final i = l.indexWhere((x) => x is Map && x['id'] == it['id']);
        if (i >= 0) {
          l[i] = it;
        } else {
          l.insert(0, it);
        }
        state?[k] = l;
      case 'remove':
        final k = m['coll'] as String;
        final l = List<dynamic>.from((state?[k] as List?) ?? const []);
        l.removeWhere((x) => x is Map && x['id'] == m['id']);
        state?[k] = l;
      case 'set':
        state?[m['key'] as String] = m['value'];
      case 'reply':
        _replies.remove(m['req'])?.call(m);
      case 'denied':
        _replies.remove(m['req'])?.call({'ok': false, 'error': 'denied'});
    }
    notifyListeners();
  }

  void _clearSession() {
    session = null;
    state = null;
    prefs.remove('wt.session');
  }

  // ---------- what screens call ----------
  void login(String user, String pass, Reply cb) {
    if (link != Link.live) {
      cb({'offline': true});
      return;
    }
    _auth = cb;
    _send({'type': 'login', 'username': user, 'password': pass});
  }

  void logout() {
    final tk = session?['token'];
    if (tk != null) _send({'type': 'logout', 'token': tk});
    signedOut = 'out';
    _clearSession();
    notifyListeners();
  }

  /// An action with an answer: {ok, ...} or {ok: false, error}.
  void request(Json a, [Reply? cb]) {
    if (link != Link.live || session == null) {
      cb?.call({'ok': false, 'error': 'offline'});
      return;
    }
    final n = ++_req;
    if (cb != null) _replies[n] = cb;
    _send({...a, 'token': session!['token'], 'req': n});
  }

  /// After a first password change the account no longer has to change it.
  void passwordChanged() {
    final u = user;
    if (u == null) return;
    session = {...session!, 'user': {...u, 'must_change': false}};
    prefs.setString('wt.session', jsonEncode(session));
    notifyListeners();
  }

  @override
  void dispose() {
    _drop();
    super.dispose();
  }
}
