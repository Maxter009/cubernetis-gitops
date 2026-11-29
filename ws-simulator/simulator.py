"""WebSocket-Geraete-Simulator mit Live-Dashboard.

Jedes Geraet haelt eine WebSocket-Sitzung zur App. Es beendet sie selbst nach einer
zufaelligen Dauer (SESSION_MIN..SESSION_MAX Sekunden), oder der Server schliesst sie
nach spaetestens 120 s ("max-lifetime"). Danach verbindet sich das Geraet sofort neu.

Jedes Sitzungsende wird eingeordnet:
  regulaer   - Client-Ende (1000) oder Server "max-lifetime" (1000)
  ABBRUCH    - alles andere (z. B. 1001/1006, Pod beendet, Netzwerkfehler)
Ein unterbrechungsfreies Deployment heisst: Abbrueche bleiben bei 0.
"""
import asyncio
import json
import os
import random
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedError, InvalidStatus

TARGET = os.environ.get("TARGET_URL", "ws://ws-app:80/ws")
DEVICES = int(os.environ.get("DEVICES", "20"))
SESSION_MIN = float(os.environ.get("SESSION_MIN", "20"))
SESSION_MAX = float(os.environ.get("SESSION_MAX", "180"))  # > 120 -> ein Teil endet durch den Server
ENV_NAME = os.environ.get("ENV_NAME", "env-rolling")
STRATEGY = os.environ.get("STRATEGY", "")
PORT = int(os.environ.get("PORT", "8080"))

lock = threading.Lock()
devices = {}
pods = {}
events = deque(maxlen=60)
stats = {"sessions": 0, "ended_client": 0, "ended_server": 0, "interrupted": 0, "rejected": 0, "failed": 0}


def event(kind, text):
    with lock:
        events.appendleft({"ts": time.time(), "kind": kind, "text": text})


def set_dev(dev_id, **kw):
    with lock:
        devices.setdefault(dev_id, {"id": dev_id}).update(kw)


async def device_loop(dev_id):
    await asyncio.sleep(random.uniform(0, 3))
    while True:
        session_len = random.uniform(SESSION_MIN, SESSION_MAX)
        set_dev(dev_id, status="verbindet")
        try:
            async with connect(TARGET, additional_headers={"X-Device-ID": dev_id},
                               open_timeout=3, ping_interval=20) as ws:
                t0 = time.time()
                pod = None
                with lock:
                    stats["sessions"] += 1
                ended = None
                try:
                    async with asyncio.timeout(session_len):
                        async for raw in ws:
                            m = json.loads(raw)
                            pod = m["pod"]
                            set_dev(dev_id, status="verbunden", pod=pod, version=m["version"],
                                    color=m["color"], since=t0, draining=m["draining"])
                            with lock:
                                pods[pod] = {"pod": pod, "version": m["version"], "color": m["color"],
                                             "draining": m["draining"], "seen": time.time()}
                except TimeoutError:
                    await ws.close(1000, "client-done")
                    ended = "client"
                dur = time.time() - t0
                if ended is None:
                    if ws.close_code == 1000 and ws.close_reason == "max-lifetime":
                        ended = "server"
                    else:
                        ended = f"abbruch (Code {ws.close_code}, {ws.close_reason or '-'})"
                with lock:
                    if ended == "client":
                        stats["ended_client"] += 1
                    elif ended == "server":
                        stats["ended_server"] += 1
                    else:
                        stats["interrupted"] += 1
                if ended in ("client", "server"):
                    why = "Geraet beendet" if ended == "client" else "max. 2 min erreicht"
                    event("ok", f"{dev_id}: Sitzung auf {pod} regulaer beendet nach {dur:.0f}s ({why})")
                else:
                    event("err", f"{dev_id}: ABBRUCH auf {pod} nach {dur:.0f}s - {ended}")
        except ConnectionClosedError as exc:
            with lock:
                stats["interrupted"] += 1
            event("err", f"{dev_id}: ABBRUCH - {exc}")
        except InvalidStatus as exc:
            with lock:
                stats["rejected"] += 1
            event("warn", f"{dev_id}: Verbindungsaufbau abgelehnt (HTTP {exc.response.status_code}), neuer Versuch")
            await asyncio.sleep(0.3)
        except Exception as exc:  # noqa: BLE001
            with lock:
                stats["failed"] += 1
            event("warn", f"{dev_id}: Verbindungsaufbau fehlgeschlagen ({type(exc).__name__}), neuer Versuch")
            await asyncio.sleep(1)


def snapshot():
    now = time.time()
    with lock:
        devs = [dict(devices[k]) for k in sorted(devices)]
        live = {}
        for d in devs:
            if d.get("status") == "verbunden" and d.get("pod"):
                live[d["pod"]] = live.get(d["pod"], 0) + 1
        pod_list = []
        for p in sorted(pods.values(), key=lambda x: (x["version"], x["pod"])):
            if live.get(p["pod"]) or now - p["seen"] < 3:
                pod_list.append({**p, "connections": live.get(p["pod"], 0)})
        return {"now": now, "devices": devs, "pods": pod_list, "stats": dict(stats), "events": list(events)}


DASHBOARD = r"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<title>WebSocket-Geraete - __ENV__</title>
<style>
:root{--blue:#2563eb;--green:#16a34a;--gray:#6b7280;--bg:#0f172a;--card:#1e293b;--fg:#e2e8f0;--red:#f87171;--amber:#fbbf24}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,sans-serif;background:var(--bg);color:var(--fg);padding:24px}
h1{margin:0 0 4px;font-size:1.6rem}.sub{opacity:.7;margin-bottom:18px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:18px}
.kpi{background:var(--card);border-radius:10px;padding:12px 14px}.kpi b{display:block;font-size:1.7rem;font-variant-numeric:tabular-nums}
.kpi span{opacity:.75;font-size:.85rem}.kpi.good b{color:#4ade80}.kpi.bad b{color:var(--red)}
.pods{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:18px}
.pod{background:var(--card);border-radius:10px;padding:10px 12px;border-left:5px solid var(--gray);min-width:230px}
.pod.blue{border-left-color:var(--blue)}.pod.green{border-left-color:var(--green)}
.pod small{opacity:.75}.drain{color:var(--amber);font-weight:600}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}
.dev{border-radius:10px;padding:10px;background:var(--card);border:3px solid var(--gray)}
.dev.blue{border-color:var(--blue);background:#1e3a8a55}.dev.green{border-color:var(--green);background:#14532d66}
.dev.off{border-style:dashed;opacity:.6}.dev b{display:block}.dev small{opacity:.75;font-size:.72rem;word-break:break-all}
.age{height:5px;background:#0003;border-radius:3px;margin-top:6px;overflow:hidden}.age i{display:block;height:100%;background:var(--fg);opacity:.7}
.card{background:var(--card);border-radius:10px;padding:14px;margin-top:18px}.card h3{margin:0 0 8px;font-size:1rem}
ul{list-style:none;margin:0;padding:0;font-size:.85rem;max-height:300px;overflow:auto}li{padding:2px 0}
li.err{color:var(--red);font-weight:600}li.warn{color:var(--amber)}
</style></head><body>
<h1>WebSocket-Geraete: __ENV__</h1><div class="sub">__STRATEGY__</div>
<div class="kpis" id="kpis"></div>
<div class="pods" id="pods"></div>
<div class="grid" id="grid"></div>
<div class="card"><h3>Ereignisse (neueste oben)</h3><ul id="events"></ul></div>
<script>
async function tick(){
  try{
    const d = await (await fetch('api/state')).json();
    const s = d.stats;
    const conn = d.devices.filter(x=>x.status==='verbunden').length;
    document.getElementById('kpis').innerHTML = [
      ['', conn+' / '+d.devices.length, 'Geraete verbunden'],
      ['', s.sessions, 'Sitzungen gesamt'],
      ['', s.ended_client+s.ended_server, 'regulaer beendet'],
      [s.interrupted? 'bad':'good', s.interrupted, 'Abbrueche durch Deployment'],
      ['', s.rejected+s.failed, 'Neuversuche beim Verbinden']
    ].map(k=>`<div class="kpi ${k[0]}"><b>${k[1]}</b><span>${k[2]}</span></div>`).join('');
    document.getElementById('pods').innerHTML = d.pods.map(p=>`<div class="pod ${p.color}">
      <b>v${p.version}</b> &middot; ${p.connections} Sitzung(en) ${p.draining?'<span class="drain">&middot; laeuft aus (Drain)</span>':''}<br><small>${p.pod}</small></div>`).join('');
    document.getElementById('grid').innerHTML = d.devices.map(x=>{
      const on = x.status==='verbunden'; const age = on? Math.max(0,d.now - x.since):0;
      return `<div class="dev ${on?x.color:'off'}"><b>${x.id}</b>${on?'v'+x.version+' &middot; '+Math.round(age)+' s':x.status}
      <br><small>${on?x.pod:''}${on&&x.draining?' (Drain)':''}</small><div class="age"><i style="width:${Math.min(100,age/120*100)}%"></i></div></div>`}).join('');
    document.getElementById('events').innerHTML = d.events.map(e=>
      `<li class="${e.kind}">${new Date(e.ts*1000).toLocaleTimeString()} &middot; ${e.text}</li>`).join('');
  }catch(e){}
}
setInterval(tick,1000); tick();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body, ctype):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/state"):
            self._send(200, json.dumps(snapshot()), "application/json")
        elif self.path.startswith("/healthz"):
            self._send(200, "ok", "text/plain")
        else:
            page = DASHBOARD.replace("__ENV__", ENV_NAME).replace("__STRATEGY__", STRATEGY)
            self._send(200, page, "text/html; charset=utf-8")

    def log_message(self, *args):
        pass


async def main():
    threading.Thread(target=ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever, daemon=True).start()
    print(f"ws-simulator: {DEVICES} Geraete -> {TARGET}", flush=True)
    await asyncio.gather(*(device_loop(f"geraet-{i:02d}") for i in range(1, DEVICES + 1)))


if __name__ == "__main__":
    asyncio.run(main())
