/* Gives the Flutter app the same words and the same map as the web screens.
   Run from mobile/: node tools/export_assets.js   (again whenever watchtower/i18n.js or the map changes) */
const fs = require('fs'), vm = require('vm'), path = require('path');
const web = path.join(__dirname, '..', '..', 'watchtower'), out = path.join(__dirname, '..', 'assets');
const ctx = { window: {} }; vm.createContext(ctx);
for (const f of ['i18n.js', 'map/bargou.js']) vm.runInContext(fs.readFileSync(path.join(web, f), 'utf8'), ctx);
fs.writeFileSync(path.join(out, 'i18n.json'), JSON.stringify(ctx.window.I18N.strings));
fs.writeFileSync(path.join(out, 'basemap.json'), JSON.stringify(ctx.window.BASEMAP));
for (const f of ['bargou.jpg', 'bargou-plan.jpg']) fs.copyFileSync(path.join(web, 'map', f), path.join(out, 'map', f));
console.log('strings:', Object.keys(ctx.window.I18N.strings).map(l => l + ' ' + Object.keys(ctx.window.I18N.strings[l]).length).join(', '),
  '| map:', ctx.window.BASEMAP.w + 'x' + ctx.window.BASEMAP.h, Object.keys(ctx.window.BASEMAP).join(' '));
