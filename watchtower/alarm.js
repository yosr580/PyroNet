/* Alarm: loud siren (synthesised, so it works offline), system notifications and vibration.
   Browsers only allow sound after the user has touched the page once, and only allow system
   notifications on HTTPS or localhost. Both limits are reported in the settings so nobody
   assumes an alert will ring when it cannot. */
(function () {
  'use strict';
  var ctx = null, siren = null, listeners = [];
  var prefs = {
    sound: localStorage.getItem('wt.sound') !== '0',
    vibrate: localStorage.getItem('wt.vibrate') !== '0',
    notify: localStorage.getItem('wt.notify') !== '0'
  };
  var MAX_MS = 120000;  // a siren never rings longer than 2 minutes on its own

  function changed() { listeners.forEach(function (f) { f(); }); }
  function audio() {
    if (!ctx) {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      ctx = new AC();
      ctx.onstatechange = changed;
    }
    return ctx;
  }
  /* sound needs one touch on the page: resume the audio engine on the first one */
  function unlock() {
    var c = audio();
    if (c && c.state !== 'running') c.resume().then(changed, function () {});
  }
  ['pointerdown', 'keydown', 'touchend'].forEach(function (ev) { window.addEventListener(ev, unlock, { capture: true, passive: true }); });

  /* Siren: two detuned oscillators swept by a low-frequency oscillator.
     'alert' is a slow wail (smoke to check); 'fire' a fast yelp (fire confirmed). */
  function start(kind, ms) {
    if (!prefs.sound) return false;
    var c = audio(); if (!c) return false;
    if (c.state !== 'running') c.resume();
    stop(true);
    var now = c.currentTime;
    var out = c.createGain(); out.gain.setValueAtTime(0, now); out.gain.linearRampToValueAtTime(0.9, now + 0.08);
    var comp = c.createDynamicsCompressor(); comp.threshold.value = -10; comp.ratio.value = 6;
    var lfo = c.createOscillator(), depth = c.createGain();
    lfo.type = kind === 'fire' ? 'sawtooth' : 'triangle';
    lfo.frequency.value = kind === 'fire' ? 3.2 : 0.55;
    depth.gain.value = kind === 'fire' ? 320 : 420;
    var base = kind === 'fire' ? 980 : 900;
    var o1 = c.createOscillator(), o2 = c.createOscillator();
    o1.type = 'sawtooth'; o2.type = 'square';
    o1.frequency.value = base; o2.frequency.value = base * 1.006;
    var mix2 = c.createGain(); mix2.gain.value = 0.35;
    lfo.connect(depth); depth.connect(o1.frequency); depth.connect(o2.frequency);
    o1.connect(out); o2.connect(mix2); mix2.connect(out); out.connect(comp); comp.connect(c.destination);
    [lfo, o1, o2].forEach(function (o) { o.start(now); });
    siren = { kind: kind, nodes: [lfo, o1, o2], out: out, timer: setTimeout(stop, ms || MAX_MS) };
    changed();
    return true;
  }
  function stop(quiet) {
    if (!siren) return;
    var s = siren, c = ctx; siren = null;
    clearTimeout(s.timer);
    try {
      s.out.gain.cancelScheduledValues(c.currentTime);
      s.out.gain.setValueAtTime(s.out.gain.value, c.currentTime);
      s.out.gain.linearRampToValueAtTime(0, c.currentTime + 0.15);
      s.nodes.forEach(function (o) { o.stop(c.currentTime + 0.2); });
    } catch (e) { /* already stopped */ }
    if (!quiet) changed();
  }

  /* ---------- system notifications ---------- */
  var swReg = null;
  if ('serviceWorker' in navigator && window.isSecureContext && location.protocol !== 'file:') {
    navigator.serviceWorker.register('sw.js').then(function (r) { swReg = r; }, function () {});
    navigator.serviceWorker.addEventListener('message', function (e) {
      if (e.data && e.data.open && window.App && window.App.openAlert) window.App.openAlert(e.data.open);
    });
  }
  function notifyState() {
    if (!('Notification' in window)) return 'unsupported';
    if (!window.isSecureContext || location.protocol === 'file:') return 'insecure';
    if (Notification.permission === 'denied') return 'denied';
    if (Notification.permission === 'granted') return 'ok';
    return 'ask';
  }
  function askNotify() {
    if (notifyState() !== 'ask') return;
    Notification.requestPermission().then(changed, changed);
  }
  function notify(title, body, tag, data) {
    if (!prefs.notify || notifyState() !== 'ok') return;
    var opts = { body: body, tag: tag, renotify: true, requireInteraction: true, data: data || {}, icon: 'icon.svg', badge: 'icon.svg', vibrate: [400, 150, 400, 150, 800] };
    try {
      if (swReg && swReg.showNotification) swReg.showNotification(title, opts);
      else {
        var n = new Notification(title, opts);
        n.onclick = function () { window.focus(); if (data && data.alert && window.App && window.App.openAlert) window.App.openAlert(data.alert); n.close(); };
      }
    } catch (e) { /* some mobile browsers only allow the service-worker path */ }
  }
  function buzz(pattern) {
    if (prefs.vibrate && navigator.vibrate) { try { navigator.vibrate(pattern); } catch (e) { /* ignored */ } }
  }

  window.Alarm = {
    prefs: prefs,
    set: function (k, v) {
      prefs[k] = v; localStorage.setItem('wt.' + k, v ? '1' : '0');
      if (k === 'sound' && !v) stop();
      if (k === 'notify' && v) askNotify();
      changed();
    },
    start: start, stop: stop, notify: notify, buzz: buzz, askNotify: askNotify, unlock: unlock,
    ringing: function () { return siren ? siren.kind : null; },
    locked: function () { return prefs.sound && (!ctx || ctx.state !== 'running'); },
    notifyState: notifyState,
    onChange: function (f) { listeners.push(f); }
  };
})();
