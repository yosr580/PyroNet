import 'package:flutter/material.dart';
import 'i18n.dart';
import 'theme.dart';
import 'store.dart';

/// The dashboard's signature: four crop marks at the corners of what matters.
class CropMarks extends StatelessWidget {
  final Widget child;
  final double inset, size;
  final Color? color;
  const CropMarks({super.key, required this.child, this.inset = 0, this.size = 10, this.color});
  @override
  Widget build(BuildContext context) => CustomPaint(
        foregroundPainter: _Crop(color ?? context.tok.line3, inset, size),
        child: child,
      );
}

class _Crop extends CustomPainter {
  final Color c;
  final double inset, s;
  _Crop(this.c, this.inset, this.s);
  @override
  void paint(Canvas canvas, Size z) {
    final p = Paint()
      ..color = c
      ..strokeWidth = 1.5
      ..style = PaintingStyle.stroke;
    final l = inset, t = inset, r = z.width - inset, b = z.height - inset;
    final path = Path()
      ..moveTo(l, t + s)..lineTo(l, t)..lineTo(l + s, t)
      ..moveTo(r - s, t)..lineTo(r, t)..lineTo(r, t + s)
      ..moveTo(r, b - s)..lineTo(r, b)..lineTo(r - s, b)
      ..moveTo(l + s, b)..lineTo(l, b)..lineTo(l, b - s);
    canvas.drawPath(path, p);
  }

  @override
  bool shouldRepaint(_Crop o) => o.c != c;
}

/// The wordmark: a small flame-on-tower glyph and the name.
class Brand extends StatelessWidget {
  final double size;
  const Brand({super.key, this.size = 18});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return Row(mainAxisSize: MainAxisSize.min, children: [
      Container(
        width: size + 10, height: size + 10,
        decoration: BoxDecoration(color: k.bg3, borderRadius: BorderRadius.circular(8), border: Border.all(color: k.line2)),
        child: Icon(Icons.cell_tower_rounded, size: size, color: k.fire),
      ),
      const SizedBox(width: 10),
      Text('Watchtower', style: TextStyle(fontFamily: 'Plex', fontSize: size, fontWeight: FontWeight.w500, color: k.ink)),
    ]);
  }
}

/// A level as a small coloured tag: calm, watch, suspected, fire.
class LevelTag extends StatelessWidget {
  final int level;
  final String? text;
  const LevelTag(this.level, {super.key, this.text});
  @override
  Widget build(BuildContext context) {
    final c = context.tok.level(level);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(color: c.withOpacity(.14), borderRadius: BorderRadius.circular(6), border: Border.all(color: c.withOpacity(.35))),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Container(width: 6, height: 6, decoration: BoxDecoration(color: c, shape: BoxShape.circle)),
        const SizedBox(width: 6),
        Text(text ?? t('lvl$level'), style: TextStyle(color: c, fontSize: 12, fontWeight: FontWeight.w500, height: 1.2)),
      ]),
    );
  }
}

/// Zone and sensor, in mono: "Z2 · N07".
class RefTag extends StatelessWidget {
  final String? zone, node;
  final VoidCallback? onTap;
  const RefTag({super.key, this.zone, this.node, this.onTap});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    final s = [if (zone != null) zone, if (node != null) node].join(' · ');
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(6),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
        decoration: BoxDecoration(borderRadius: BorderRadius.circular(6), border: Border.all(color: k.line2)),
        child: Text(s, textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, fontSize: 12, color: k.ink2, height: 1.2)),
      ),
    );
  }
}

/// A flat card on a hairline.
class Panel extends StatelessWidget {
  final Widget child;
  final EdgeInsetsGeometry padding;
  final Color? edge;
  final VoidCallback? onTap;
  const Panel({super.key, required this.child, this.padding = const EdgeInsets.all(16), this.edge, this.onTap});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return Material(
      color: k.bg1,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14), side: BorderSide(color: k.line)),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Container(
          decoration: edge == null ? null : BoxDecoration(border: BorderDirectional(start: BorderSide(color: edge!, width: 3))),
          padding: padding,
          child: child,
        ),
      ),
    );
  }
}

/// Live or not, in one dot and a word.
class LinkDot extends StatelessWidget {
  final Link link;
  final String? mode;
  const LinkDot(this.link, {super.key, this.mode});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    final live = link == Link.live;
    final c = live ? (mode == 'sim' ? k.watch : k.calm) : k.fire;
    final s = live ? (mode == 'sim' ? t('conn_demo') : t('conn_live')) : t('conn_lost');
    return Row(mainAxisSize: MainAxisSize.min, children: [
      _Pulse(color: c, on: live),
      const SizedBox(width: 6),
      Text(s, style: TextStyle(fontSize: 12, color: k.ink2)),
    ]);
  }
}

/// The live dot breathes only while the link is live: it says "this is happening now".
class _Pulse extends StatefulWidget {
  final Color color;
  final bool on;
  const _Pulse({required this.color, required this.on});
  @override
  State<_Pulse> createState() => _PulseState();
}

class _PulseState extends State<_Pulse> with SingleTickerProviderStateMixin {
  late final AnimationController a = AnimationController(vsync: this, duration: const Duration(milliseconds: 1800));
  @override
  void initState() {
    super.initState();
    if (widget.on) a.repeat();
  }

  @override
  void didUpdateWidget(_Pulse o) {
    super.didUpdateWidget(o);
    if (widget.on && !a.isAnimating) a.repeat();
    if (!widget.on) a.stop();
  }

  @override
  void dispose() {
    a.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => SizedBox(
        width: 14, height: 14,
        child: AnimatedBuilder(
          animation: a,
          builder: (_, __) => CustomPaint(painter: _PulseP(widget.color, widget.on ? a.value : 0)),
        ),
      );
}

class _PulseP extends CustomPainter {
  final Color c;
  final double v;
  _PulseP(this.c, this.v);
  @override
  void paint(Canvas canvas, Size s) {
    final o = s.center(Offset.zero);
    if (v > 0) canvas.drawCircle(o, 3 + 4 * v, Paint()..color = c.withOpacity(.35 * (1 - v)));
    canvas.drawCircle(o, 3.5, Paint()..color = c);
  }

  @override
  bool shouldRepaint(_PulseP o) => o.v != v || o.c != c;
}

/// A heading over a list, with an optional quiet count.
class SectionHead extends StatelessWidget {
  final String text;
  final String? trailing;
  const SectionHead(this.text, {super.key, this.trailing});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return Padding(
      padding: const EdgeInsets.fromLTRB(4, 8, 4, 8),
      child: Row(children: [
        Expanded(child: Text(text, style: Theme.of(context).textTheme.titleMedium)),
        if (trailing != null) Text(trailing!, style: TextStyle(fontFamily: mono, fontSize: 12, color: k.ink3)),
      ]),
    );
  }
}

/// Nothing to show, said calmly.
class Empty extends StatelessWidget {
  final IconData icon;
  final String text;
  const Empty(this.icon, this.text, {super.key});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    return Panel(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 20),
      child: Row(children: [
        Icon(icon, size: 18, color: k.calm),
        const SizedBox(width: 10),
        Expanded(child: Text(text, style: TextStyle(color: k.ink2))),
      ]),
    );
  }
}

void toast(BuildContext context, String msg, {IconData icon = Icons.check_rounded, Color? color}) {
  final k = context.tok;
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(
      content: Row(children: [Icon(icon, size: 18, color: color ?? k.calm), const SizedBox(width: 10), Expanded(child: Text(msg))]),
      duration: const Duration(seconds: 3),
    ));
}
