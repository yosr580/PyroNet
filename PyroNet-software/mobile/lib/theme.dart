import 'package:flutter/cupertino.dart' show CupertinoPageTransitionsBuilder;   // moved out of material in Flutter 3.4x
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// The web dashboard's tokens (app.css), as one ThemeExtension per theme.
@immutable
class Tok extends ThemeExtension<Tok> {
  final Color deep, page, bg1, bg2, bg3, raise, line, line2, line3, ink, ink2, ink3, inkHi;
  final Color calm, watch, susp, fire, fireFill, fireInk, series, cool, route;
  final bool dark;
  const Tok({
    required this.deep, required this.page, required this.bg1, required this.bg2, required this.bg3, required this.raise,
    required this.line, required this.line2, required this.line3, required this.ink, required this.ink2, required this.ink3,
    required this.inkHi, required this.calm, required this.watch, required this.susp, required this.fire, required this.fireFill,
    required this.fireInk, required this.series, required this.cool, required this.route, required this.dark,
  });

  static const _d = Color(0xFFECE7DC), _l = Color(0xFF1F201C);
  static final night = Tok(
    deep: const Color(0xFF090A09), page: const Color(0xFF0D0F0E), bg1: const Color(0xFF121513), bg2: const Color(0xFF181B19),
    bg3: const Color(0xFF1F2320), raise: const Color(0xFF151816),
    line: _d.withOpacity(.075), line2: _d.withOpacity(.14), line3: _d.withOpacity(.26),
    ink: _d, ink2: const Color(0xFFACA799), ink3: const Color(0xFF878376), inkHi: const Color(0xFFFFF8EA),
    calm: const Color(0xFF7FB08F), watch: const Color(0xFFD6A74A), susp: const Color(0xFFE3843F), fire: const Color(0xFFE5533F),
    fireFill: const Color(0xFFC43D2E), fireInk: const Color(0xFFFF9A85), series: const Color(0xFF4F9AD6),
    cool: const Color(0xFF8FB0C4), route: const Color(0xFF4B9BFF), dark: true,
  );
  static final day = Tok(
    deep: const Color(0xFFE7E3DA), page: const Color(0xFFF3F0EA), bg1: const Color(0xFFFBFAF7), bg2: const Color(0xFFF4F1EB),
    bg3: const Color(0xFFEBE7DF), raise: const Color(0xFFFDFCFA),
    line: _l.withOpacity(.08), line2: _l.withOpacity(.14), line3: _l.withOpacity(.26),
    ink: _l, ink2: const Color(0xFF55554E), ink3: const Color(0xFF73726A), inkHi: Colors.black,
    calm: const Color(0xFF3B7D58), watch: const Color(0xFFA8700A), susp: const Color(0xFFC35F17), fire: const Color(0xFFCF3B27),
    fireFill: const Color(0xFFC03421), fireInk: const Color(0xFFAD2D1B), series: const Color(0xFF2C6AA6),
    cool: const Color(0xFF3E6C8B), route: const Color(0xFF2459C2), dark: false,
  );

  /// Calm, watch, suspected, fire.
  Color level(int l) => l >= 3 ? fire : l == 2 ? susp : l == 1 ? watch : calm;

  @override
  Tok copyWith() => this;
  @override
  Tok lerp(ThemeExtension<Tok>? other, double t) => (other is Tok && t > .5) ? other : this;
}

extension TokX on BuildContext {
  Tok get tok => Theme.of(this).extension<Tok>()!;
}

const mono = 'PlexMono';

/// Android's status and navigation bars in the app's colours. Each AppBar applies this, so it has to live in the
/// theme: a style set once at start-up is overridden by the first AppBar on screen.
SystemUiOverlayStyle systemBars(Tok k) => SystemUiOverlayStyle(
      statusBarColor: Colors.transparent,
      statusBarIconBrightness: k.dark ? Brightness.light : Brightness.dark,
      statusBarBrightness: k.dark ? Brightness.dark : Brightness.light,
      systemNavigationBarColor: k.bg1,
      systemNavigationBarDividerColor: k.bg1,
      systemNavigationBarIconBrightness: k.dark ? Brightness.light : Brightness.dark,
    );

ThemeData buildTheme(Tok k, String lang) {
  final family = lang == 'ar' ? 'PlexArabic' : 'Plex';
  final scheme = ColorScheme(
    brightness: k.dark ? Brightness.dark : Brightness.light,
    primary: k.ink, onPrimary: k.page, secondary: k.cool, onSecondary: k.page,
    error: k.fire, onError: Colors.white, surface: k.bg1, onSurface: k.ink,
  );
  final base = ThemeData(useMaterial3: true, colorScheme: scheme, fontFamily: family);
  final r10 = RoundedRectangleBorder(borderRadius: BorderRadius.circular(10));
  return base.copyWith(
    extensions: [k],
    scaffoldBackgroundColor: k.page,
    canvasColor: k.bg1,
    dividerColor: k.line2,
    splashFactory: InkSparkle.splashFactory,
    textTheme: base.textTheme.apply(bodyColor: k.ink, displayColor: k.ink, fontFamily: family).copyWith(
          titleLarge: TextStyle(fontFamily: family, fontSize: 20, fontWeight: FontWeight.w500, color: k.ink, height: 1.3),
          titleMedium: TextStyle(fontFamily: family, fontSize: 16, fontWeight: FontWeight.w500, color: k.ink, height: 1.35),
          bodyLarge: TextStyle(fontFamily: family, fontSize: 16, color: k.ink, height: 1.5),
          bodyMedium: TextStyle(fontFamily: family, fontSize: 14, color: k.ink, height: 1.5),
          bodySmall: TextStyle(fontFamily: family, fontSize: 13, color: k.ink2, height: 1.45),
          labelSmall: TextStyle(fontFamily: family, fontSize: 12, color: k.ink3, letterSpacing: 0),
        ),
    appBarTheme: AppBarTheme(
      backgroundColor: k.page, surfaceTintColor: Colors.transparent, foregroundColor: k.ink, elevation: 0,
      scrolledUnderElevation: 0, centerTitle: false,
      titleTextStyle: TextStyle(fontFamily: family, fontSize: 18, fontWeight: FontWeight.w500, color: k.ink),
      systemOverlayStyle: systemBars(k),
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: k.bg1, surfaceTintColor: Colors.transparent, indicatorColor: k.bg3, height: 64,
      labelTextStyle: WidgetStateProperty.resolveWith((s) => TextStyle(
          fontFamily: family, fontSize: 12, fontWeight: FontWeight.w500,
          color: s.contains(WidgetState.selected) ? k.ink : k.ink3)),
      iconTheme: WidgetStateProperty.resolveWith((s) => IconThemeData(size: 22, color: s.contains(WidgetState.selected) ? k.ink : k.ink3)),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: k.ink, foregroundColor: k.page, minimumSize: const Size(48, 48), shape: r10,
        textStyle: TextStyle(fontFamily: family, fontSize: 15, fontWeight: FontWeight.w500),
        disabledBackgroundColor: k.bg3, disabledForegroundColor: k.ink3,
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: k.ink, minimumSize: const Size(48, 48), shape: r10, side: BorderSide(color: k.line3),
        textStyle: TextStyle(fontFamily: family, fontSize: 15, fontWeight: FontWeight.w500),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(foregroundColor: k.ink2, shape: r10,
          textStyle: TextStyle(fontFamily: family, fontSize: 14, fontWeight: FontWeight.w500)),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true, fillColor: k.bg2, isDense: false,
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
      labelStyle: TextStyle(color: k.ink2), floatingLabelStyle: TextStyle(color: k.ink2),
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide(color: k.line2)),
      enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide(color: k.line2)),
      focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide(color: k.ink2, width: 1.5)),
      errorBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide(color: k.fire)),
    ),
    bottomSheetTheme: BottomSheetThemeData(
      backgroundColor: k.raise, surfaceTintColor: Colors.transparent, showDragHandle: true, dragHandleColor: k.line3,
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(20))),
    ),
    snackBarTheme: SnackBarThemeData(
      backgroundColor: k.raise, contentTextStyle: TextStyle(fontFamily: family, color: k.ink, fontSize: 14),
      behavior: SnackBarBehavior.floating, shape: r10,
    ),
    listTileTheme: ListTileThemeData(iconColor: k.ink2, textColor: k.ink),
    dividerTheme: DividerThemeData(color: k.line, space: 1, thickness: 1),
    pageTransitionsTheme: const PageTransitionsTheme(builders: {
      TargetPlatform.android: FadeUpwardsPageTransitionsBuilder(),
      TargetPlatform.iOS: CupertinoPageTransitionsBuilder(),
    }),
  );
}
