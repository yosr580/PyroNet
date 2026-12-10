import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'i18n.dart';
import 'store.dart';
import 'theme.dart';
import 'screens/connect.dart';
import 'screens/login.dart';
import 'screens/password.dart';
import 'screens/home.dart';
import 'screens/basemap.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await I18n.load();
  await Basemap.load();
  final store = Store(await SharedPreferences.getInstance());
  I18n.lang = store.lang;
  store.connect();
  runApp(WatchtowerApp(store: store));
}

/// Hands the store to every screen below it.
class Scope extends InheritedNotifier<Store> {
  const Scope({super.key, required Store store, required super.child}) : super(notifier: store);
  static Store of(BuildContext c) => c.dependOnInheritedWidgetOfExactType<Scope>()!.notifier!;
  static Store read(BuildContext c) => c.getInheritedWidgetOfExactType<Scope>()!.notifier!;
}

class WatchtowerApp extends StatefulWidget {
  final Store store;
  const WatchtowerApp({super.key, required this.store});
  @override
  State<WatchtowerApp> createState() => _AppState();
}

class _AppState extends State<WatchtowerApp> with WidgetsBindingObserver {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    if (s == AppLifecycleState.resumed) widget.store.wake();
  }

  @override
  Widget build(BuildContext context) {
    return Scope(
      store: widget.store,
      child: ListenableBuilder(
        listenable: widget.store,
        builder: (context, _) {
          final st = widget.store;
          I18n.lang = st.lang;
          final mode = st.theme == 'light' ? ThemeMode.light : st.theme == 'dark' ? ThemeMode.dark : ThemeMode.system;
          return MaterialApp(
            title: 'Watchtower',
            debugShowCheckedModeBanner: false,
            theme: buildTheme(Tok.day, st.lang),
            darkTheme: buildTheme(Tok.night, st.lang),
            themeMode: mode,
            locale: Locale(st.lang),
            supportedLocales: const [Locale('fr'), Locale('ar'), Locale('en')],
            localizationsDelegates: const [
              GlobalMaterialLocalizations.delegate,
              GlobalWidgetsLocalizations.delegate,
              GlobalCupertinoLocalizations.delegate,
            ],
            // Screens without an AppBar (sign-in, the map) get the same bar colours from here.
            builder: (context, child) => AnnotatedRegion<SystemUiOverlayStyle>(value: systemBars(context.tok), child: child!),
            home: const Root(),
          );
        },
      ),
    );
  }
}

/// Which screen the app is on follows from the store alone.
class Root extends StatelessWidget {
  const Root({super.key});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context);
    final Widget page;
    if (st.node == null) {
      page = const ConnectScreen(key: ValueKey('connect'));
    } else if (st.session == null) {
      page = const LoginScreen(key: ValueKey('login'));
    } else if (st.mustChange) {
      page = const PasswordScreen(first: true, key: ValueKey('first'));
    } else if (st.state == null) {
      page = const _Waiting(key: ValueKey('wait'));
    } else {
      page = const HomeShell(key: ValueKey('home'));
    }
    return AnimatedSwitcher(duration: const Duration(milliseconds: 220), child: page);
  }
}

class _Waiting extends StatelessWidget {
  const _Waiting({super.key});
  @override
  Widget build(BuildContext context) {
    final k = context.tok, st = Scope.of(context);
    return Scaffold(
      body: Center(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          SizedBox(width: 24, height: 24, child: CircularProgressIndicator(strokeWidth: 2, color: k.ink2)),
          const SizedBox(height: 16),
          Text(st.link == Link.lost ? t('conn_lost') : t('m_connecting'), style: TextStyle(color: k.ink2)),
          const SizedBox(height: 24),
          TextButton(onPressed: st.logout, child: Text(t('logout'))),
        ]),
      ),
    );
  }
}
