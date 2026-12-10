import 'dart:convert';
import 'package:flutter/services.dart';

/// The web dashboard's strings (assets/i18n.json, exported from watchtower/i18n.js) plus the few words only the
/// phone needs. Same keys, same {var} placeholders.
class I18n {
  static Map<String, dynamic> _s = {};
  static String lang = 'fr';
  static const langs = ['fr', 'ar', 'en'];
  static const label = {'fr': 'Français', 'ar': 'العربية', 'en': 'English'};

  static const _app = <String, Map<String, String>>{
    'en': {
      'm_node': 'Central node',
      'm_node_sub': 'The address of the PyroNet node on the local network.',
      'm_node_hint': '192.168.4.1:8000',
      'm_node_go': 'Connect',
      'm_node_bad': 'Enter an address like 192.168.4.1:8000.',
      'm_node_change': 'Change the node',
      'm_connecting': 'Connecting…',
      'm_settings': 'Settings',
      'm_language': 'Language',
      'm_theme': 'Theme',
      'm_theme_system': 'Same as the phone',
      'm_account': 'Account',
      'm_more': 'More',
      'm_next_step': 'This screen comes in the next version of the app. Use the web dashboard meanwhile.',
      'm_level': 'Level',
      'm_recent': 'Recent',
      'm_fires': 'Fires',
      'm_open': 'Open',
    },
    'fr': {
      'm_node': 'Nœud central',
      'm_node_sub': 'L’adresse du nœud PyroNet sur le réseau local.',
      'm_node_hint': '192.168.4.1:8000',
      'm_node_go': 'Se connecter',
      'm_node_bad': 'Entrez une adresse comme 192.168.4.1:8000.',
      'm_node_change': 'Changer de nœud',
      'm_connecting': 'Connexion…',
      'm_settings': 'Réglages',
      'm_language': 'Langue',
      'm_theme': 'Thème',
      'm_theme_system': 'Comme le téléphone',
      'm_account': 'Compte',
      'm_more': 'Plus',
      'm_next_step': 'Cet écran arrive dans la prochaine version de l’application. Utilisez le tableau de bord web en attendant.',
      'm_level': 'Niveau',
      'm_recent': 'Récentes',
      'm_fires': 'Feux',
      'm_open': 'Ouvrir',
    },
    'ar': {
      'm_node': 'العقدة المركزية',
      'm_node_sub': 'عنوان عقدة PyroNet على الشبكة المحلية.',
      'm_node_hint': '192.168.4.1:8000',
      'm_node_go': 'اتصال',
      'm_node_bad': 'أدخلوا عنوانًا مثل 192.168.4.1:8000.',
      'm_node_change': 'تغيير العقدة',
      'm_connecting': 'جارٍ الاتصال…',
      'm_settings': 'الإعدادات',
      'm_language': 'اللغة',
      'm_theme': 'المظهر',
      'm_theme_system': 'مثل الهاتف',
      'm_account': 'الحساب',
      'm_more': 'المزيد',
      'm_next_step': 'تأتي هذه الشاشة في الإصدار القادم من التطبيق. استعملوا لوحة الويب في الأثناء.',
      'm_level': 'المستوى',
      'm_recent': 'الأخيرة',
      'm_fires': 'الحرائق',
      'm_open': 'فتح',
    },
  };

  static Future<void> load() async {
    _s = jsonDecode(await rootBundle.loadString('assets/i18n.json')) as Map<String, dynamic>;
  }

  static bool get rtl => lang == 'ar';

  static String t(String key, [Map<String, Object?>? vars]) {
    Object? s = (_s[lang] as Map?)?[key] ?? _app[lang]?[key] ?? (_s['en'] as Map?)?[key] ?? _app['en']![key];
    if (s is! String) return key;
    if (vars != null) {
      s = s.replaceAllMapped(RegExp(r'\{(\w+)\}'), (m) {
        final v = vars[m[1]];
        return v == null ? m[0]! : '$v';
      });
    }
    return s;
  }

  /// A place name in three languages.
  static String nm(Object? o) {
    if (o == null) return '';
    if (o is String) return o;
    if (o is Map) return (o[lang] ?? o['fr'] ?? o['en'] ?? '').toString();
    return '$o';
  }

  /// Compass heading (0 = north, clockwise) to a direction word.
  static String dir(num deg) {
    final i = (((deg % 360) + 360) % 360 / 45).round() % 8;
    final d = (_s[lang] as Map?)?['dirs'] ?? (_s['en'] as Map)['dirs'];
    return (d as List)[i].toString();
  }

  /// A decimal number as the language writes it (2.7 -> 2,7 in French).
  static String num1(Object? x) {
    final s = '$x';
    return lang == 'fr' && RegExp(r'^\d+\.\d+$').hasMatch(s) ? s.replaceFirst('.', ',') : s;
  }
}

String t(String key, [Map<String, Object?>? vars]) => I18n.t(key, vars);
String nm(Object? o) => I18n.nm(o);

String pad2(int n) => n.toString().padLeft(2, '0');
String hm(num? ts) {
  if (ts == null) return '';
  final d = DateTime.fromMillisecondsSinceEpoch(ts.toInt());
  return '${pad2(d.hour)}:${pad2(d.minute)}';
}

/// The time alone today, with the day otherwise: "21:45" yesterday reads as a time still to come.
String dhm(num ts) {
  final d = DateTime.fromMillisecondsSinceEpoch(ts.toInt()), n = DateTime.now();
  if (d.year == n.year && d.month == n.month && d.day == n.day) return hm(ts);
  return '${pad2(d.day)}/${pad2(d.month)} ${hm(ts)}';
}

String ago(num ts) {
  final s = ((DateTime.now().millisecondsSinceEpoch - ts) / 1000).round().clamp(0, 1 << 31);
  if (s < 60) return t('ago_s', {'n': s});
  if (s < 3600) return t('ago_m', {'n': s ~/ 60});
  if (s < 86400) return t('ago_h', {'n': s ~/ 3600});
  final d = DateTime.fromMillisecondsSinceEpoch(ts.toInt());
  return '${d.day}/${pad2(d.month)} ${hm(ts)}';
}
