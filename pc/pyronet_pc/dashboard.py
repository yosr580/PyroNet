"""Local web dashboard (standard library only): http://127.0.0.1:8080

GET  /            the page
GET  /state       JSON state of the pipeline
GET  /frame.jpg   latest camera frame
POST /weather     ffmc, fwi, wind (form fields)  -> updates the danger model inputs
POST /label?label=clear|smoke|fire   saves the current camera frame for training the camera model
                  (data/raw/live_captures/<camera>/<YYYYMMDD>/, the format read by notebook 3)
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import config as C

PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>PyroNet PC</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font-family:system-ui,sans-serif;margin:0;background:#f4f4f2;color:#222}
header{padding:14px 20px;color:#fff;font-size:22px;font-weight:600}
.L0{background:#3a7d44}.L1{background:#c9a227}.L2{background:#d9822b}.L3{background:#c0392b}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px;padding:14px}
.card{background:#fff;border-radius:8px;padding:14px;box-shadow:0 1px 3px #0002}
.big{font-size:34px;font-weight:700}.muted{color:#777;font-size:13px}
table{border-collapse:collapse;width:100%;font-size:14px}td{padding:3px 6px;border-bottom:1px solid #eee}
img{max-width:100%;border-radius:6px;background:#ddd;min-height:120px}
button{padding:8px 12px;margin:3px;border:0;border-radius:6px;cursor:pointer}
input{width:70px}
</style></head><body>
<header id="hdr" class="L0">PyroNet &mdash; <span id="lvl">SENTINEL</span> <span id="status" class="muted" style="color:#fff"></span></header>
<main>
<div class="card"><div class="muted">Event score S = 0.6 S_node + 25 P(fire day) + 15 [corroboration]</div>
<div class="big" id="score">-</div><div>Cues: <b id="cues">-</b></div>
<div>Gas model P(fire): <b id="pgas">-</b> <span class="muted" id="gthr"></span></div>
<div>Camera CNN P(fire): <b id="pcam">-</b> <span class="muted" id="cthr"></span></div>
<svg id="chart" width="100%" height="120" viewBox="0 0 450 100" preserveAspectRatio="none"></svg>
<div class="muted">last 15 min: <span style="color:#c0392b">gas model</span>, <span style="color:#2c6fbb">camera</span></div></div>
<div class="card"><b>Regional danger</b><div class="big" id="dclass">-</div>
<div id="dline" class="muted"></div>
<form id="wf">FFMC <input name="ffmc"> FWI <input name="fwi"> wind km/h <input name="wind"> <button>Update</button></form></div>
<div class="card"><b>Camera</b><br><img id="frame" alt="no camera"><br>
<span class="muted">Label this frame for training:</span><br>
<button onclick="lab('clear')">1 Clear</button><button onclick="lab('smoke')">2 Smoke</button><button onclick="lab('fire')">3 Fire</button>
<div id="labmsg" class="muted"></div></div>
<div class="card"><b>Sensors and features</b><table id="feat"></table><div class="muted" id="nodemsg"></div></div>
<div class="card"><b>Alerts</b><table id="alerts"></table><div class="muted" id="logf"></div></div>
</main>
<script>
const NAMES=%NAMES%;
async function tick(){
 const s=await (await fetch('/state')).json();
 document.getElementById('hdr').className='L'+(s.level||0);
 document.getElementById('lvl').textContent=s.level_name||'-';
 document.getElementById('status').textContent=' '+(s.status||'');
 document.getElementById('score').textContent=s.event_score??'-';
 document.getElementById('cues').textContent=(s.cues&&s.cues.length)?s.cues.join(' + '):'none';
 document.getElementById('pgas').textContent=s.p_gas!=null?s.p_gas.toFixed(2):'-';
 document.getElementById('gthr').textContent=s.gas_threshold?'(alarm at '+s.gas_threshold+')':'';
 document.getElementById('pcam').textContent=s.p_cam!=null?s.p_cam.toFixed(2):(s.camera?'waiting':'no camera');
 document.getElementById('cthr').textContent=s.camera?'(alarm at '+s.cam_threshold+' on 3 frames)':'';
 if(s.weather){const w=s.weather;document.getElementById('dclass').textContent=w.danger_class;
  document.getElementById('dline').textContent='P(fire day) '+(100*w.p_fire_day).toFixed(0)+' % | FFMC '+w.ffmc+' FWI '+w.fwi+' wind '+w.wind_kmh+' km/h | ISI '+w.isi;}
 let rows='';if(s.raw){rows+='<tr><td>MQ-2/4/5/7 (mV)</td><td>'+s.raw.mq.map(v=>v.toFixed(0)).join(' / ')+'</td></tr>';
  rows+='<tr><td>T / RH</td><td>'+(s.raw.temp!=null?s.raw.temp.toFixed(1):'-')+' C / '+(s.raw.rh!=null?s.raw.rh.toFixed(0):'-')+' %</td></tr>';}
 if(s.features)s.features.forEach((v,i)=>rows+='<tr><td>'+NAMES[i]+'</td><td>'+v.toFixed(2)+'</td></tr>');
 if(s.node_vs_pc_max_diff!=null)rows+='<tr><td>node vs PC features</td><td>max diff '+s.node_vs_pc_max_diff.toFixed(3)+'</td></tr>';
 document.getElementById('feat').innerHTML=rows;
 document.getElementById('nodemsg').textContent=s.last_node_message||'';
 document.getElementById('alerts').innerHTML=(s.alerts||[]).map(a=>'<tr><td>'+a.time+'</td><td>FIRE</td><td>S '+a.event_score+'</td><td>'+a.cues.join('+')+'</td></tr>').join('')||'<tr><td>none</td></tr>';
 document.getElementById('logf').textContent='log: '+(s.log_file||'');
 const h=s.history||[];const pts=k=>h.map((e,i)=>e[k]==null?null:(i*450/Math.max(h.length-1,1)).toFixed(1)+','+(100-100*e[k]).toFixed(1)).filter(x=>x).join(' ');
 document.getElementById('chart').innerHTML='<polyline fill="none" stroke="#c0392b" stroke-width="2" points="'+pts('p_gas')+'"/><polyline fill="none" stroke="#2c6fbb" stroke-width="2" points="'+pts('p_cam')+'"/>';
 if(s.camera)document.getElementById('frame').src='/frame.jpg?'+Date.now();
}
async function lab(l){const r=await (await fetch('/label?label='+l,{method:'POST'})).json();document.getElementById('labmsg').textContent=r.saved||r.error;}
document.addEventListener('keydown',e=>{if(e.target.tagName==='INPUT')return;if(e.key==='1')lab('clear');if(e.key==='2')lab('smoke');if(e.key==='3')lab('fire');});
document.getElementById('wf').onsubmit=async e=>{e.preventDefault();await fetch('/weather',{method:'POST',body:new URLSearchParams(new FormData(e.target))});};
setInterval(tick,2000);tick();
</script></body></html>"""


def serve(pipeline, port: int = 8080, camera_id: str = "FIELD"):
    page = PAGE.replace("%NAMES%", json.dumps(list(C.FEATURES))).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, body: bytes, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                self.send(200, page, "text/html; charset=utf-8")
            elif path == "/state":
                self.send(200, json.dumps(pipeline.snapshot()).encode(), "application/json")
            elif path == "/frame.jpg" and pipeline.cam and pipeline.cam.last_jpeg:
                self.send(200, pipeline.cam.last_jpeg, "image/jpeg")
            else:
                self.send(404, b"not found", "text/plain")

        def do_POST(self):
            url = urlparse(self.path)
            if url.path == "/weather":
                n = int(self.headers.get("Content-Length", 0))
                q = parse_qs(self.rfile.read(n).decode())
                try:
                    w = pipeline.weather
                    get = lambda k, d: float(q[k][0]) if q.get(k) and q[k][0] else d
                    pipeline.set_weather(get("ffmc", w["ffmc"]), get("fwi", w["fwi"]), get("wind", w["wind_kmh"]))
                    self.send(200, b"{}", "application/json")
                except ValueError:
                    self.send(400, b'{"error":"numbers expected"}', "application/json")
            elif url.path == "/label":
                label = parse_qs(url.query).get("label", [""])[0]
                cam = pipeline.cam
                if label not in ("clear", "smoke", "fire") or not cam or not cam.last_jpeg:
                    self.send(400, b'{"error":"no camera frame or bad label"}', "application/json")
                    return
                now = datetime.now()
                folder = C.ROOT / "data" / "raw" / "live_captures" / camera_id / now.strftime("%Y%m%d")
                folder.mkdir(parents=True, exist_ok=True)
                stem = now.strftime("%H%M%S_%f") + f"_{label}"
                (folder / f"{stem}.jpg").write_bytes(cam.last_jpeg)
                side = dict(camera=camera_id, label=label, fire=int(label == "fire"), smoke=int(label == "smoke"),
                            p_fire_model=cam.last_p, time=now.isoformat(timespec="seconds"))
                (folder / f"{stem}.json").write_text(json.dumps(side))
                self.send(200, json.dumps({"saved": f"{label}: {folder.name}/{stem}.jpg"}).encode(), "application/json")
            else:
                self.send(404, b"not found", "text/plain")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
