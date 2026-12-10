/* Service worker: shows alert notifications (needed on Android) and keeps the app usable
   if the page is reloaded while the link to the central node is down.
   Network first, cache as fallback, so a new version on the node is always picked up. */
var CACHE = 'watchtower-v16';
var SHELL = ['./', 'index.html', 'app.css', 'app.js', 'i18n.js', 'route.js', 'alarm.js', 'icon.svg',
  'map/bargou.js', 'map/graph.js', 'map/bargou.jpg', 'map/bargou-plan.jpg', 'map/bargou-relief.jpg'];

self.addEventListener('install', function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) { return c.addAll(SHELL); }).catch(function () {}));
  self.skipWaiting();
});
self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function (e) {
  var req = e.request;
  var url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== self.location.origin) return;
  if (url.pathname.indexOf('/cam/') === 0 || url.pathname.indexOf('/field/') === 0) return;     // camera and sensor history: live, never cached
  e.respondWith(fetch(req).then(function (res) {
    if (res.ok) { var copy = res.clone(); caches.open(CACHE).then(function (c) { c.put(req, copy); }); }
    return res;
  }).catch(function () { return caches.match(req); }));
});
self.addEventListener('notificationclick', function (e) {
  e.notification.close();
  var alert = e.notification.data && e.notification.data.alert;
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (list) {
    for (var i = 0; i < list.length; i++) {
      if ('focus' in list[i]) { list[i].postMessage({ open: alert }); return list[i].focus(); }
    }
    return self.clients.openWindow(alert ? './?alert=' + encodeURIComponent(alert) : './');
  }));
});
