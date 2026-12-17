"""Small loopback-only control panel for xRadioText."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_PAGE = """<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>xRadioText</title>
<style>
:root{color-scheme:dark;--bg:#101411;--panel:#191f1b;--line:#303a33;--muted:#9da99f;--green:#a7dfb4;--white:#edf3ee}*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 80% 0,#25382b,var(--bg) 55%);color:var(--white);font:16px/1.5 system-ui,sans-serif}.wrap{max-width:880px;margin:auto;padding:36px 22px}header{display:flex;justify-content:space-between;align-items:center;margin-bottom:26px}h1{font-size:1.4rem;margin:0;letter-spacing:.02em}.tag{color:var(--muted);font-size:.85rem}.card{background:var(--panel);border:1px solid var(--line);border-radius:18px;padding:22px;margin:14px 0}.label{color:var(--muted);font-size:.77rem;text-transform:uppercase;letter-spacing:.12em}.station{font-size:1.5rem;font-weight:650;margin:4px 0 12px}.screen{background:#07100a;border:1px solid #29382d;border-radius:12px;padding:18px;color:#b8f5c5;font:600 1.15rem/1.6 ui-monospace,monospace;min-height:94px;overflow-wrap:anywhere;box-shadow:inset 0 0 28px #102719}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:16px}.metric{background:#121713;border-radius:10px;padding:11px}.metric b{display:block;font-size:1rem}.controls{display:flex;gap:10px;flex-wrap:wrap}input{min-width:0;flex:1;background:#101511;color:var(--white);border:1px solid var(--line);border-radius:9px;padding:12px;font:inherit}button{background:var(--green);color:#112016;border:0;border-radius:9px;padding:11px 16px;font:600 .95rem system-ui;cursor:pointer}button.secondary{background:#28342b;color:var(--white);border:1px solid #3c4a3f}button:focus-visible,input:focus-visible{outline:2px solid var(--green);outline-offset:2px}.hint{color:var(--muted);font-size:.88rem;margin:10px 0 0}.status{color:var(--green)}@media(max-width:560px){.wrap{padding:22px 14px}.grid{grid-template-columns:repeat(2,1fr)}.controls{display:grid;grid-template-columns:1fr 1fr}.controls input{grid-column:1/-1}}
</style><div class=wrap><header><h1>xRadioText</h1><span class=tag>LOCAL CONTROL</span></header><section class=card><div class=label>Encoder output</div><div id=station class=station>Connecting…</div><div class=screen aria-live=polite><div id=line1>Waiting for status</div><div id=line2></div></div><div class=grid id=metrics></div></section><section class=card><div class=label>RadioText control</div><p class=hint>Preview and set a manual message. Choose Automatic to return to show updates.</p><div class=controls style='margin-top:14px'><input id=message maxlength=63 aria-label='RadioText message' placeholder='Up to 63 printable ASCII characters'><button id=apply>Set message</button><button id=auto class=secondary>Automatic</button></div><div id=preview class=hint style="overflow-wrap:anywhere;white-space:pre-wrap"></div><p class='hint status' id=feedback role=status></p></section></div>
<script>
const $=id=>document.getElementById(id);function clean(x){return String(x??'')};function preview(){const s=$('message').value;$('preview').textContent=s?'Preview: '+s+' ('+s.length+'/63)':''}$('message').addEventListener('input',preview);async function refresh(){try{const r=await fetch('/api/status',{cache:'no-store'});if(!r.ok)throw Error();const d=await r.json();$('station').textContent=clean(d.station)||'Station';$('line1').textContent=clean(d.text)||'No RadioText';$('line2').textContent=[clean(d.title),clean(d.artist)].filter(Boolean).join(' / ');$('metrics').replaceChildren(...[['State',d.state],['Mode',d.mode],['Groups',d.groups],['Padding',d.padding],['Peak',d.peak],['Override',d.override?'Manual':'Automatic']].map(([a,b])=>{const e=document.createElement('div');e.className='metric';const l=document.createElement('span');l.className='label';l.textContent=a;const v=document.createElement('b');v.textContent=clean(b??'—');e.append(l,v);return e}));}catch{$('station').textContent='Status unavailable'}}async function send(value){$('feedback').textContent='Saving…';try{const r=await fetch('/api/override',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:value})});const d=await r.json();if(!r.ok)throw Error(d.error||'Request failed');$('feedback').textContent=value?'Manual message set':'Automatic updates restored';refresh()}catch(e){$('feedback').textContent=e.message}}$('apply').onclick=()=>send($('message').value);$('auto').onclick=()=>{$('message').value='';preview();send('')};refresh();setInterval(refresh,2000);
</script></html>"""


@contextmanager
def serve(port, get_status, set_override):
    """Serve a dashboard on loopback; callbacks run on request threads."""
    if not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("port must be between 0 and 65535")

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def log_message(self, *_args):
            pass

        def respond(self, code, body, content_type="application/json; charset=utf-8"):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'",
            )
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)

        def safe_origin(self):
            host = self.headers.get("Host", "").lower()
            expected = f"127.0.0.1:{server.server_port}"
            if host not in (expected, f"localhost:{server.server_port}"):
                return False
            origin = self.headers.get("Origin")
            return not origin or origin == "http://" + host

        def do_GET(self):
            if not self.safe_origin():
                return self.respond(403, '{"error":"forbidden"}')
            if self.path == "/":
                return self.respond(200, _PAGE, "text/html; charset=utf-8")
            if self.path == "/api/status":
                return self.respond(200, json.dumps(get_status(), ensure_ascii=True))
            self.respond(404, '{"error":"not found"}')

        def do_POST(self):
            if self.path != "/api/override" or not self.safe_origin():
                return self.respond(403, '{"error":"forbidden"}')
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if (
                    not 0 < length <= 4096
                    or self.headers.get_content_type() != "application/json"
                ):
                    raise ValueError
                payload = json.loads(self.rfile.read(length))
                value = payload["text"]
                if (
                    not isinstance(value, str)
                    or len(value) > 63
                    or any(not (32 <= ord(c) <= 126) for c in value)
                ):
                    raise ValueError
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                return self.respond(
                    400, '{"error":"Use up to 63 printable ASCII characters"}'
                )
            set_override(value)
            self.respond(200, '{"ok":true}')

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    thread = threading.Thread(
        target=server.serve_forever, name="xRadioText-dashboard", daemon=True
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
