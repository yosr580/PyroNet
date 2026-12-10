import 'dart:convert';
import 'dart:ui';
import 'package:flutter/services.dart';

/// The offline base map exported from watchtower/map/bargou.js: image size, scale and the road geometry.
class Basemap {
  static double w = 1800, h = 1231, mPerPx = 9.496;
  static String attribution = '';
  static List<({int c, Path path})> roads = [];

  static Future<void> load() async {
    final b = jsonDecode(await rootBundle.loadString('assets/basemap.json')) as Map<String, dynamic>;
    w = (b['w'] as num).toDouble();
    h = (b['h'] as num).toDouble();
    mPerPx = (b['m_per_px'] as num).toDouble();
    attribution = (b['attribution'] ?? '') as String;
    roads = [
      for (final r in (b['roads'] as List))
        (c: (r['c'] as num).toInt(), path: _path(r['p'] as List)),
    ];
    roads.sort((a, b) => b.c.compareTo(a.c));      // small tracks first, main roads on top
  }

  static Path _path(List pts) {
    final p = Path();
    for (var i = 0; i < pts.length; i++) {
      final x = (pts[i][0] as num).toDouble(), y = (pts[i][1] as num).toDouble();
      i == 0 ? p.moveTo(x, y) : p.lineTo(x, y);
    }
    return p;
  }
}
