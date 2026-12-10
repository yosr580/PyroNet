import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:http/http.dart' as http;
import '../i18n.dart';
import '../main.dart';
import '../store.dart';
import '../theme.dart';
import 'basemap.dart';

/// The lookout camera: live, or any stored moment, with the clips the node kept around alerts.
/// A simulated camera (cam.sim) is drawn here; a real one is the node's MJPEG stream and stored frames:
///   GET /cam/<id>/live?token=        multipart/x-mixed-replace JPEG frames
///   GET /cam/<id>/frame?token=&at=   the stored frame nearest that time

int nowMs() => DateTime.now().millisecondsSinceEpoch;
double _d(Object? v) => (v as num).toDouble();
double bearingDeg(Map a, Map b) => (math.atan2(_d(b['x']) - _d(a['x']), -(_d(b['y']) - _d(a['y']))) * 180 / math.pi + 360) % 360;
String dm(num ts) {
  final d = DateTime.fromMillisecondsSinceEpoch(ts.toInt());
  return '${pad2(d.day)}/${pad2(d.month)}';
}

String clock(num ts) {
  final d = DateTime.fromMillisecondsSinceEpoch(ts.toInt());
  return '${pad2(d.hour)}:${pad2(d.minute)}:${pad2(d.second)}';
}

/// The camera and clip that recorded this alert or fire, if any.
({Json cam, Json clip})? clipFor(Store st, Object? src) {
  if (src == null) return null;
  for (final c in st.list('cameras')) {
    for (final k in ((c['clips'] as List?) ?? const [])) {
      if (k['src'] == src) return (cam: c, clip: k as Json);
    }
  }
  return null;
}

void openCam(BuildContext context, String id, {num? at, bool play = false}) {
  Navigator.of(context).push(MaterialPageRoute(builder: (_) => CamViewer(id: id, at: at, play: play)));
}

/// The button on an alert or fire card when the camera recorded it.
class CamClipButton extends StatelessWidget {
  final Object? src;
  const CamClipButton(this.src, {super.key});
  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok;
    final x = clipFor(st, src);
    if (x == null) return const SizedBox.shrink();
    return OutlinedButton.icon(
      onPressed: () => openCam(context, x.cam['id'] as String, at: x.clip['from'] as num, play: true),
      icon: const Icon(Icons.videocam_outlined, size: 18),
      label: Text.rich(TextSpan(children: [
        TextSpan(text: t('cam_btn')),
        if (x.clip['view'] != true) TextSpan(text: '  ${t('cam_out')}', style: TextStyle(fontSize: 12, color: k.ink3)),
      ])),
    );
  }
}

class CamViewer extends StatefulWidget {
  final String id;
  final num? at;
  final bool play;
  const CamViewer({super.key, required this.id, this.at, this.play = false});
  @override
  State<CamViewer> createState() => _CamViewerState();
}

class _CamViewerState extends State<CamViewer> with SingleTickerProviderStateMixin {
  bool live = true, play = false;
  double? at;            // the moment shown when not live
  int speed = 10;
  double span = 6 * 3600e3;
  double? end;           // right edge of the timeline when looking back far
  final shown = ValueNotifier<double>(nowMs().toDouble());
  late final Ticker ticker;
  Duration last = Duration.zero;
  double drawn = 0;
  int sec = 0;

  @override
  void initState() {
    super.initState();
    if (widget.at != null) {
      live = false;
      at = widget.at!.toDouble();
      play = widget.play;
      span = at! < nowMs() - 6 * 3600e3 ? 3600e3 : 6 * 3600e3;
      _frame();
    }
    ticker = createTicker(_tick)..start();
  }

  @override
  void dispose() {
    ticker.dispose();
    shown.dispose();
    super.dispose();
  }

  Json? get cam => Scope.read(context).byId('cameras', widget.id);

  void _tick(Duration el) {
    final dt = last == Duration.zero ? 0.0 : math.min(250.0, (el - last).inMicroseconds / 1000);
    last = el;
    final now = nowMs().toDouble();
    if (!live && play && at != null) {
      at = at! + dt * speed;
      if (at! >= now - 1000) {
        setState(() {
          live = true;
          at = null;
          play = false;
          end = null;
        });
      }
    }
    // 15 pictures a second is plenty for smoke; the rest of the page changes once a second
    if (now - drawn >= 66) {
      drawn = now;
      shown.value = live ? now : at!;
    }
    if (now ~/ 1000 != sec) {
      sec = now ~/ 1000;
      if (mounted) setState(() {});
    }
  }

  /// Keep the playhead inside the timeline's window.
  void _frame() {
    final now = nowMs().toDouble();
    if (at == null) {
      end = null;
      return;
    }
    final e = end ?? now;
    if (at! < e - span || at! > e) end = math.min(now, at! + span * .25);
    if (end != null && end! > now - 60e3) end = null;
  }

  void seek(double ts, {bool? playing}) {
    final c = cam;
    if (c == null) return;
    final now = nowMs().toDouble();
    setState(() {
      if (ts >= now - 2000) {
        live = true;
        at = null;
        play = false;
        end = null;
      } else {
        var oldest = c['sim'] == true ? now - _d(c['keep_h']) * 3600e3 : double.infinity;
        for (final r in ((c['rec'] as List?) ?? const [])) {
          oldest = math.min(oldest, _d(r[0]));
        }
        for (final k in ((c['clips'] as List?) ?? const [])) {
          oldest = math.min(oldest, _d(k['from']));
        }
        live = false;
        at = math.max(ts, oldest.isInfinite ? ts : oldest);
        if (playing != null) play = playing;
      }
      _frame();
      shown.value = live ? now : at!;
    });
  }

  double step(Json c) {
    final inClip = at != null && ((c['clips'] as List?) ?? const []).any((k) => at! >= _d(k['from']) && at! <= _d(k['to'] ?? nowMs()));
    return c['sim'] == true || inClip ? 1000 : _d(c['every_s']) * 1000;
  }

  @override
  Widget build(BuildContext context) {
    final st = Scope.of(context), k = context.tok, tt = Theme.of(context).textTheme;
    final c = st.byId('cameras', widget.id);
    if (c == null) {
      return Scaffold(appBar: AppBar(), body: Center(child: Text(t('cam_offline'))));
    }
    final z = st.byId('zones', c['zone']);
    final sim = c['sim'] == true, online = c['online'] == true;
    final now = nowMs().toDouble();
    final clips = ((c['clips'] as List?) ?? const []).cast<Json>().toList()..sort((a, b) => _d(b['t0']).compareTo(_d(a['t0'])));
    final s = step(c);
    final tok = st.session?['token'] ?? '';
    final base = 'http://${st.node}/cam/${Uri.encodeComponent(widget.id)}';

    Widget tool(IconData ic, String tip, VoidCallback? f, {bool big = false}) => IconButton(
          tooltip: tip,
          onPressed: f,
          iconSize: big ? 30 : 22,
          style: IconButton.styleFrom(
            backgroundColor: big ? k.ink : null,
            foregroundColor: big ? k.page : k.ink,
            disabledForegroundColor: k.ink3.withOpacity(.5),
            disabledBackgroundColor: big ? k.bg3 : null,
            minimumSize: Size(big ? 56 : 44, big ? 56 : 44),
          ),
          icon: Icon(ic),
        );

    Widget seg<T>(List<(T, String)> items, T cur, void Function(T) on) => Container(
          padding: const EdgeInsets.all(3),
          decoration: BoxDecoration(color: k.bg2, borderRadius: BorderRadius.circular(10), border: Border.all(color: k.line)),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            for (final (v, label) in items)
              GestureDetector(
                onTap: () => on(v),
                child: AnimatedContainer(
                  duration: const Duration(milliseconds: 150),
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
                  decoration: BoxDecoration(color: v == cur ? k.bg1 : Colors.transparent, borderRadius: BorderRadius.circular(7),
                      border: Border.all(color: v == cur ? k.line2 : Colors.transparent)),
                  child: Text(label, style: TextStyle(fontSize: 13, fontWeight: FontWeight.w500, color: v == cur ? k.ink : k.ink3)),
                ),
              ),
          ]),
        );

    return Scaffold(
      backgroundColor: k.page,
      appBar: AppBar(
        title: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(nm(c['name']), style: tt.titleMedium),
          Text('${z != null ? '${z['id']} · ${nm(z['name'])} · ' : ''}${t('cam_dir_v', {'d': I18n.dir(_d(c['dir'])), 'deg': c['dir'], 'f': c['fov']})}',
              style: TextStyle(fontSize: 12, color: k.ink3)),
        ]),
        actions: [
          if (live)
            Padding(
              padding: const EdgeInsetsDirectional.only(end: 16),
              child: _LiveTag(on: sim || online, text: sim || online ? t('cam_live') : t('cam_offline')),
            )
          else
            Padding(
              padding: const EdgeInsetsDirectional.only(end: 8),
              child: TextButton(onPressed: () => seek(now), child: Text(t('cam_back'))),
            ),
        ],
      ),
      body: ListView(padding: const EdgeInsets.only(bottom: 24), children: [
        // the picture: always dark, it is a camera
        AspectRatio(
          aspectRatio: 4 / 3,
          child: ColoredBox(
            color: Colors.black,
            child: Stack(fit: StackFit.expand, children: [
              if (sim)
                RepaintBoundary(child: CustomPaint(painter: SimPainter(cam: c, weather: (st.state?['weather'] as Map?) ?? const {}, ts: shown)))
              else if (live)
                (online ? MjpegView(url: '$base/live?token=${Uri.encodeComponent('$tok')}') : const SizedBox())
              else
                ValueListenableBuilder<double>(
                  valueListenable: shown,
                  builder: (_, v, __) {
                    // one request per step: a new frame only when the playhead moved past the stored interval
                    final want = (v / s).round() * s;
                    return Image.network('$base/frame?token=${Uri.encodeComponent('$tok')}&at=${want.round()}',
                        fit: BoxFit.contain, gaplessPlayback: true, errorBuilder: (_, __, ___) => _Msg(t('cam_nothing')));
                  },
                ),
              ValueListenableBuilder<double>(
                valueListenable: shown,
                builder: (_, v, __) {
                  String? msg;
                  if (!live && !camHas(c, v)) msg = t('cam_nothing');
                  if (live && !sim && !online) {
                    msg = c['last'] != null ? t('cam_since', {'t': hm(c['last'] as num)}) : t('cam_offline');
                  }
                  return Stack(fit: StackFit.expand, children: [
                    PositionedDirectional(
                      top: 10, start: 10,
                      child: Row(children: [
                        _Osd(clock(v), mono: true),
                        if (sim) ...[const SizedBox(width: 6), _Osd(t('cam_sim'))],
                      ]),
                    ),
                    if (msg != null) _Msg(msg),
                  ]);
                },
              ),
            ]),
          ),
        ),
        // compass: bearings, the sensors in view, what is being recorded
        Directionality(
          textDirection: TextDirection.ltr,
          child: SizedBox(
            height: 42,
            child: ValueListenableBuilder<double>(
              valueListenable: shown,
              builder: (_, v, __) => CustomPaint(painter: _Compass(c, st.list('nodes'), v, k), size: Size.infinite),
            ),
          ),
        ),
        const SizedBox(height: 8),
        Row(mainAxisAlignment: MainAxisAlignment.center, children: [
          tool(Icons.fast_rewind_rounded, t('cam_m1'), () => seek((live ? now : at!) - 60000, playing: false)),
          tool(Icons.skip_previous_rounded, t('cam_prev'), () => seek((live ? now : at!) - s, playing: false)),
          const SizedBox(width: 8),
          tool(play && !live ? Icons.pause_rounded : Icons.play_arrow_rounded, t(play && !live ? 'cam_pause' : 'cam_play'),
              live ? null : () => setState(() => play = !play), big: true),
          const SizedBox(width: 8),
          tool(Icons.skip_next_rounded, t('cam_next'), live ? null : () => seek(at! + s, playing: false)),
          tool(Icons.fast_forward_rounded, t('cam_p1'), live ? null : () => seek(at! + 60000, playing: false)),
        ]),
        const SizedBox(height: 8),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16),
          child: Wrap(spacing: 12, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, alignment: WrapAlignment.center, children: [
            Row(mainAxisSize: MainAxisSize.min, children: [
              Text(t('cam_speed'), style: TextStyle(fontSize: 12, color: k.ink3)),
              const SizedBox(width: 8),
              seg<int>([(1, '1×'), (10, '10×'), (60, '60×')], speed, (v) => setState(() => speed = v)),
            ]),
            Row(mainAxisSize: MainAxisSize.min, children: [
              Text(t('cam_span'), style: TextStyle(fontSize: 12, color: k.ink3)),
              const SizedBox(width: 8),
              seg<double>([(3600e3, t('r_60')), (6 * 3600e3, t('cam_6h')), (24 * 3600e3, t('cam_24h'))], span, (v) => setState(() {
                    span = v;
                    _frame();
                  })),
            ]),
          ]),
        ),
        const SizedBox(height: 16),
        // timeline: time runs left to right in every language
        Directionality(
          textDirection: TextDirection.ltr,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: LayoutBuilder(builder: (context, box) {
              double tsAt(double x) => (end ?? nowMs()) - span + (x / box.maxWidth).clamp(0.0, 1.0) * span;
              return GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTapDown: (d) => seek(tsAt(d.localPosition.dx), playing: false),
                onHorizontalDragUpdate: (d) => seek(tsAt(d.localPosition.dx), playing: false),
                child: SizedBox(
                  height: 56,
                  child: ValueListenableBuilder<double>(
                    valueListenable: shown,
                    builder: (_, v, __) => CustomPaint(painter: _Timeline(c, v, end ?? nowMs().toDouble(), span, k), size: Size.infinite),
                  ),
                ),
              );
            }),
          ),
        ),
        const SizedBox(height: 16),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16),
          child: Row(children: [
            Text(t('cam_clips'), style: tt.titleMedium),
            const SizedBox(width: 8),
            Text('${clips.length}', style: TextStyle(fontFamily: mono, fontSize: 12, color: k.ink3)),
          ]),
        ),
        const SizedBox(height: 8),
        if (clips.isEmpty)
          Padding(padding: const EdgeInsets.symmetric(horizontal: 16), child: Text(t('cam_noclips'), style: TextStyle(color: k.ink2)))
        else
          for (final cl in clips) _ClipRow(cl, on: shown.value >= _d(cl['from']) && shown.value <= _d(cl['to'] ?? now), onTap: () => seek(_d(cl['from']), playing: true)),
      ]),
    );
  }
}

/// Is something recorded at this moment? (simulated cameras: the last keep_h hours, and the clips)
bool camHas(Json c, double ts) {
  final now = nowMs();
  if (c['sim'] == true && ts >= now - _d(c['keep_h']) * 3600e3) return true;
  final ev = _d(c['every_s'] ?? 5) * 2000;
  if (((c['rec'] as List?) ?? const []).any((r) => ts >= _d(r[0]) - ev && ts <= _d(r[1]) + ev)) return true;
  return ((c['clips'] as List?) ?? const []).any((k) => ts >= _d(k['from']) && ts <= _d(k['to'] ?? now));
}

Color clipColor(Tok k, Object? kind) => kind == 'fire' ? k.fire : kind == 'burn' ? k.watch : k.susp;

class _ClipRow extends StatelessWidget {
  final Json c;
  final bool on;
  final VoidCallback onTap;
  const _ClipRow(this.c, {required this.on, required this.onTap});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    final open = c['to'] == null || _d(c['to']) > nowMs();
    final len = open ? t('cam_recording') : _dur(_d(c['to']) - _d(c['from']));
    return InkWell(
      onTap: onTap,
      child: Container(
        color: on ? k.bg2 : null,
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        child: Row(children: [
          Container(width: 4, height: 32, decoration: BoxDecoration(color: clipColor(k, c['kind']), borderRadius: BorderRadius.circular(2))),
          const SizedBox(width: 12),
          Text('${dm(c['t0'] as num)} ${hm(c['t0'] as num)}', textDirection: TextDirection.ltr, style: TextStyle(fontFamily: mono, fontSize: 13, color: k.ink2)),
          const SizedBox(width: 12),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('${t('cam_k_${c['kind']}')}${c['node'] != null ? ' · ${c['node']}' : ''}', style: const TextStyle(fontWeight: FontWeight.w500)),
              Text('$len · ${t(c['view'] == true ? 'cam_in' : 'cam_out')}', style: TextStyle(fontSize: 12, color: k.ink3)),
            ]),
          ),
          Icon(Icons.play_circle_outline_rounded, size: 22, color: on ? k.ink : k.ink3),
        ]),
      ),
    );
  }

  static String _dur(double ms) {
    final m = (ms / 60e3).round();
    return m < 1 ? t('cam_lt1') : t('min_n', {'n': m});
  }
}

class _LiveTag extends StatelessWidget {
  final bool on;
  final String text;
  const _LiveTag({required this.on, required this.text});
  @override
  Widget build(BuildContext context) {
    final k = context.tok;
    final c = on ? k.fire : k.ink3;
    return Row(mainAxisSize: MainAxisSize.min, children: [
      Container(width: 8, height: 8, decoration: BoxDecoration(color: c, shape: BoxShape.circle)),
      const SizedBox(width: 6),
      Text(text, style: TextStyle(fontSize: 13, fontWeight: FontWeight.w500, color: on ? k.ink : k.ink3)),
    ]);
  }
}

class _Osd extends StatelessWidget {
  final String text;
  final bool mono;
  const _Osd(this.text, {this.mono = false});
  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(color: Colors.black.withOpacity(.55), borderRadius: BorderRadius.circular(6)),
        child: Text(text,
            textDirection: mono ? TextDirection.ltr : null,
            style: TextStyle(fontFamily: mono ? 'PlexMono' : null, fontSize: 12, color: const Color(0xFFECE7DC), fontFeatures: const [FontFeature.tabularFigures()])),
      );
}

class _Msg extends StatelessWidget {
  final String text;
  const _Msg(this.text);
  @override
  Widget build(BuildContext context) => Center(
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
          decoration: BoxDecoration(color: Colors.black.withOpacity(.6), borderRadius: BorderRadius.circular(8)),
          child: Text(text, style: const TextStyle(color: Color(0xFFECE7DC), fontSize: 13)),
        ),
      );
}

/// A live MJPEG stream: JPEG frames between FFD8 and FFD9 markers, shown as they arrive.
class MjpegView extends StatefulWidget {
  final String url;
  const MjpegView({super.key, required this.url});
  @override
  State<MjpegView> createState() => _MjpegViewState();
}

class _MjpegViewState extends State<MjpegView> {
  http.Client? client;
  StreamSubscription<List<int>>? sub;
  Uint8List? frame;
  bool failed = false;
  final buf = <int>[];

  @override
  void initState() {
    super.initState();
    _start();
  }

  @override
  void didUpdateWidget(MjpegView o) {
    super.didUpdateWidget(o);
    if (o.url != widget.url) {
      _stop();
      _start();
    }
  }

  Future<void> _start() async {
    final c = http.Client();
    client = c;
    try {
      final r = await c.send(http.Request('GET', Uri.parse(widget.url)));
      if (r.statusCode != 200) throw Exception('status ${r.statusCode}');
      sub = r.stream.listen(_chunk, onError: (_) => _fail(), onDone: _fail, cancelOnError: true);
    } catch (_) {
      _fail();
    }
  }

  void _chunk(List<int> data) {
    buf.addAll(data);
    while (true) {
      final s = _find(0xD8, 0);
      if (s < 0) {
        if (buf.length > 1) buf.removeRange(0, buf.length - 1);
        return;
      }
      final e = _find(0xD9, s + 2);
      if (e < 0) {
        if (s > 0) buf.removeRange(0, s);
        if (buf.length > 4 << 20) buf.clear();   // a broken stream never grows without end
        return;
      }
      final jpg = Uint8List.fromList(buf.sublist(s, e + 2));
      buf.removeRange(0, e + 2);
      if (mounted) setState(() => frame = jpg);
    }
  }

  int _find(int marker, int from) {
    for (var i = from; i < buf.length - 1; i++) {
      if (buf[i] == 0xFF && buf[i + 1] == marker) return i;
    }
    return -1;
  }

  void _fail() {
    if (mounted) setState(() => failed = true);
  }

  void _stop() {
    sub?.cancel();
    client?.close();       // ends the stream on the node
    buf.clear();
  }

  @override
  void dispose() {
    _stop();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (frame == null) {
      return failed ? _Msg(t('cam_offline')) : const Center(child: SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2, color: Color(0xFF878376))));
    }
    return Image.memory(frame!, fit: BoxFit.contain, gaplessPlayback: true);
  }
}

class _Compass extends CustomPainter {
  final Json cam;
  final List<Json> nodes;
  final double ts;
  final Tok k;
  _Compass(this.cam, this.nodes, this.ts, this.k);
  @override
  void paint(Canvas canvas, Size s) {
    final fov = _d(cam['fov']), a0 = _d(cam['dir']) - fov / 2;
    double? pos(double b) {
      final d = (b - a0 + 720) % 360;
      return d <= fov ? d / fov * s.width : null;
    }

    // Tags first (what is being recorded, then the sensors), each on the first row where it fits; the bearing
    // labels only where nothing else is.
    final placed = <Rect>[];
    void tag(String txt, double x, Color col, Color bg) {
      final tp = _tp(txt, col);
      for (var row = 0; row < 2; row++) {
        final r = Rect.fromLTWH((x - tp.width / 2 - 4).clamp(0.0, math.max(0.0, s.width - tp.width - 8)), 10.0 + row * 16, tp.width + 8, tp.height + 2);
        if (placed.any((o) => o.inflate(1).overlaps(r))) continue;
        placed.add(r);
        canvas.drawRRect(RRect.fromRectAndRadius(r, const Radius.circular(4)), Paint()..color = bg);
        tp.paint(canvas, r.topLeft + const Offset(4, 1));
        return;
      }
    }

    for (final c in ((cam['clips'] as List?) ?? const [])) {
      if (c['view'] != true || ts < _d(c['t0']) || ts > _d(c['to'] ?? nowMs())) continue;
      final x = pos(bearingDeg(cam, c));
      if (x != null) tag(t('cam_k_${c['kind']}'), x, Colors.white, clipColor(k, c['kind']));
    }
    for (final n in nodes) {
      final dist = math.sqrt(math.pow(_d(n['x']) - _d(cam['x']), 2) + math.pow(_d(n['y']) - _d(cam['y']), 2)) * Basemap.mPerPx;
      if (dist > _d(cam['range_m'])) continue;
      final x = pos(bearingDeg(cam, n));
      if (x != null) tag(n['id'] as String, x, k.ink2, k.bg2);
    }
    final tick = Paint()..color = k.line3..strokeWidth = 1;
    for (var b = (a0 / 10).ceil() * 10; b <= a0 + fov; b += 10) {
      final deg = ((b % 360) + 360) % 360, x = pos(deg.toDouble());
      if (x == null) continue;
      final big = b % 30 == 0;
      canvas.drawLine(Offset(x, 0), Offset(x, big ? 8 : 4), tick);
      if (!big) continue;
      final tp = _tp('$deg°', k.ink3);
      final r = Rect.fromLTWH(x - tp.width / 2, 10, tp.width, tp.height);
      if (r.left < 0 || r.right > s.width || placed.any((o) => o.inflate(4).overlaps(r))) continue;
      tp.paint(canvas, r.topLeft);
    }
  }

  TextPainter _tp(String s, Color col) => TextPainter(
        text: TextSpan(text: s, style: TextStyle(fontFamily: 'PlexMono', fontSize: 10, color: col)),
        textDirection: TextDirection.ltr,
      )..layout();

  @override
  bool shouldRepaint(_Compass o) => o.ts != ts || o.cam != cam;
}

class _Timeline extends CustomPainter {
  final Json cam;
  final double ts, end, span;
  final Tok k;
  _Timeline(this.cam, this.ts, this.end, this.span, this.k);
  @override
  void paint(Canvas canvas, Size s) {
    final start = end - span, now = nowMs().toDouble();
    double x(double v) => ((v - start) / span).clamp(0.0, 1.0) * s.width;
    const top = 4.0, h = 28.0;
    final track = RRect.fromRectAndRadius(Rect.fromLTWH(0, top, s.width, h), const Radius.circular(6));
    canvas.drawRRect(track, Paint()..color = k.bg2);
    canvas.save();
    canvas.clipRRect(track);
    final rec = cam['sim'] == true ? [[now - _d(cam['keep_h']) * 3600e3, now]] : ((cam['rec'] as List?) ?? const []);
    for (final r in rec) {
      final a = x(_d(r[0])), b = x(_d(r[1]));
      if (b > a) canvas.drawRect(Rect.fromLTRB(a, top, b, top + h), Paint()..color = k.ink.withOpacity(.12));
    }
    for (final c in ((cam['clips'] as List?) ?? const [])) {
      final a = x(_d(c['from'])), b = math.max(x(_d(c['to'] ?? now)), x(_d(c['from'])) + 3);
      final col = clipColor(k, c['kind']);
      canvas.drawRect(Rect.fromLTRB(a, top + 6, b, top + h - 6), Paint()..color = col.withOpacity(c['view'] == true ? .9 : .4));
    }
    canvas.restore();
    canvas.drawRRect(track, Paint()
      ..color = k.line2
      ..style = PaintingStyle.stroke);
    // ticks
    final tick = span <= 3600e3 ? 10 * 60e3 : span <= 6 * 3600e3 ? 3600e3 : 3 * 3600e3;
    for (var v = (start / tick).ceil() * tick; v <= end; v += tick) {
      final px = x(v);
      final tp = TextPainter(
        text: TextSpan(text: hm(v), style: TextStyle(fontFamily: 'PlexMono', fontSize: 10, color: k.ink3)),
        textDirection: TextDirection.ltr,
      )..layout();
      if (px - tp.width / 2 < 0 || px + tp.width / 2 > s.width) continue;
      canvas.drawLine(Offset(px, top + h), Offset(px, top + h + 4), Paint()..color = k.line3);
      tp.paint(canvas, Offset(px - tp.width / 2, top + h + 6));
    }
    // playhead
    final p = x(ts);
    canvas.drawLine(Offset(p, 0), Offset(p, top + h + 4), Paint()
      ..color = k.ink
      ..strokeWidth = 2);
    canvas.drawCircle(Offset(p, 2), 4, Paint()..color = k.ink);
  }

  @override
  bool shouldRepaint(_Timeline o) => o.ts != ts || o.end != end || o.span != span || o.cam != cam;
}

/// Simulated footage: hills to the east of the mast, the light of the hour, and smoke where the clips say there
/// was smoke. A function of time only, so scrubbing back shows the same thing again (same as the web dashboard).
class SimPainter extends CustomPainter {
  final Json cam;
  final Map weather;
  final ValueNotifier<double> ts;
  SimPainter({required this.cam, required this.weather, required this.ts}) : super(repaint: ts);

  static List<double> mix(List<double> a, List<double> b, double k) => [for (var i = 0; i < 3; i++) a[i] + (b[i] - a[i]) * k];
  static Color rgb(List<double> c, [double a = 1]) => Color.fromRGBO(c[0].round(), c[1].round(), c[2].round(), a.clamp(0, 1));

  @override
  void paint(Canvas canvas, Size size) {
    final cx = canvas;
    final now = ts.value, W = size.width, H = size.height;
    final d = DateTime.fromMillisecondsSinceEpoch(now.toInt());
    final hr = d.hour + d.minute / 60 + d.second / 3600;
    final day = math.max(0.0, math.min(1.0, math.min((hr - 5.6) / 1.4, (19.2 - hr) / 1.4)));
    final glow = math.max(0, 1 - (hr - 18.6).abs() / 1.1) * .9 + math.max(0, 1 - (hr - 6.4).abs() / .9) * .6;
    final top = mix([9, 13, 22], [120, 146, 168], day);
    var hor = mix([22, 28, 40], [214, 211, 198], day);
    hor = mix(hor, [222, 140, 86], glow * .7);
    cx.drawRect(Offset.zero & size, Paint()
      ..shader = LinearGradient(begin: Alignment.topCenter, end: const Alignment(0, .24), colors: [rgb(top), rgb(hor)]).createShader(Offset.zero & size));
    final a0 = _d(cam['dir']) - _d(cam['fov']) / 2, fov = _d(cam['fov']);
    double ridge(double base, double amp, double f, double seed, double x) {
      final b = a0 + x / W * fov;
      return base + amp * (math.sin(b * f + seed) * .5 - (math.sin(b * f * 2.3 + seed * 1.7)).abs() * .45 + math.sin(b * f * 7.3 + seed * 2.3) * .12 + math.sin(b * 3.1 + seed * 5) * .03);
    }

    const layers = [[.50, .035, .09, 1.3, .55], [.58, .05, .13, 4.1, .75], [.74, .07, .21, 2.2, 1.0]];
    final land = mix([12, 15, 14], [92, 98, 80], day);
    final plumes = _plumes(now);
    for (var li = 0; li < layers.length; li++) {
      final L = layers[li];
      final c = mix(hor, land, L[4] * (.55 + .45 * day));
      final p = Path()..moveTo(0, H);
      for (var x = 0.0; x <= W + 8; x += 8) {
        p.lineTo(x, H * ridge(L[0], L[1], L[2], L[3], x));
      }
      p..lineTo(W, H)..close();
      cx.drawPath(p, Paint()..color = rgb(c));
      for (final pl in plumes) {
        if (pl.layer == li) _plume(cx, pl, now, W, H, ridge(L[0], L[1], L[2], L[3], pl.x * W) * H, day);
      }
    }
    cx.drawRect(Offset.zero & size, Paint()
      ..shader = RadialGradient(colors: [Colors.transparent, Colors.black.withOpacity(.45)], stops: const [.45, 1]).createShader(Offset.zero & size));
  }

  List<({double x, double km, double e, bool fire, double seed, int layer, double drift})> _plumes(double ts) {
    final out = <({double x, double km, double e, bool fire, double seed, int layer, double drift})>[];
    final windTo = _d(weather['wind_to'] ?? 90), windK = _d(weather['wind_kmh'] ?? 20);
    for (final k in ((cam['clips'] as List?) ?? const [])) {
      if (k['view'] != true || ts < _d(k['t0'])) continue;
      final end = k['to'] == null ? double.infinity : _d(k['to']);
      final fade = ts > end ? math.max(0.0, 1 - (ts - end) / 30e3) : 1.0;
      if (fade <= 0) continue;
      final rel = ((bearingDeg(cam, k) - _d(cam['dir']) + 540) % 360) - 180;
      final km = math.sqrt(math.pow(_d(k['x']) - _d(cam['x']), 2) + math.pow(_d(k['y']) - _d(cam['y']), 2)) * Basemap.mPerPx / 1000;
      final e = math.min(1.0, (ts - _d(k['t0'])) / 8e3) * fade * (k['kind'] == 'fire' ? 1 : k['kind'] == 'burn' ? .7 : .8);
      out.add((
        x: (rel + _d(cam['fov']) / 2) / _d(cam['fov']),
        km: km,
        e: e,
        fire: k['kind'] == 'fire',
        seed: _d(k['t0']) % 997,
        layer: km > 6 ? 0 : km > 3 ? 1 : 2,
        drift: math.sin((windTo - _d(cam['dir'])) * math.pi / 180) * (.4 + windK / 60),
      ));
    }
    return out;
  }

  void _plume(Canvas cx, ({double x, double km, double e, bool fire, double seed, int layer, double drift}) p, double ts, double W, double H, double baseY, double day) {
    final s = H / (2.4 + p.km * .9), x0 = p.x * W;
    const n = 34, life = 16000.0;
    if (p.fire) {
      final fl = .75 + .25 * math.sin(ts / 90 + p.seed) * math.sin(ts / 37);
      final r = Rect.fromCircle(center: Offset(x0, baseY), radius: s * .9);
      cx.drawRect(r, Paint()
        ..shader = RadialGradient(colors: [
          Color.fromRGBO(255, 170, 80, (.9 * fl * p.e).clamp(0, 1)),
          Color.fromRGBO(230, 90, 40, (.45 * fl * p.e * (1.4 - day * .6)).clamp(0, 1)),
          const Color.fromRGBO(230, 90, 40, 0),
        ], stops: const [0, .4, 1]).createShader(r));
    }
    var c = p.fire ? [104.0, 96.0, 88.0] : [178.0, 172.0, 162.0];
    if (day < .3) c = p.fire ? [130, 78, 56] : [78, 80, 86];
    for (var i = 0; i < n; i++) {
      final ph = ((ts / life) + i / n + p.seed / 97) % 1;
      final y = baseY - ph * s * 4.2 * (.5 + .5 * p.e);
      final x = x0 + math.pow(ph, 1.4) * s * 3.2 * p.drift + math.sin(i * 12.9 + ts / 2300) * s * .12 * ph;
      final r = s * (.16 + ph * .9) * (.6 + .4 * p.e), a = math.pow(1 - ph, 1.3) * .62 * p.e;
      final rect = Rect.fromCircle(center: Offset(x, y), radius: r);
      cx.drawCircle(Offset(x, y), r, Paint()
        ..shader = RadialGradient(colors: [rgb(c, a.toDouble()), rgb(c, 0)]).createShader(rect));
    }
  }

  @override
  bool shouldRepaint(SimPainter oldDelegate) => oldDelegate.cam != cam;
}
