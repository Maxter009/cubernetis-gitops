"""WebSocket-Demo-App mit Graceful Drain.

Verhalten:
- Jede WebSocket-Sitzung lebt hoechstens MAX_SESSION_SECONDS (Standard 120 s) und wird
  dann vom Server regulaer mit Code 1000 "max-lifetime" geschlossen.
- Der Server schickt jede Sekunde einen Tick mit Version, Pod, Sitzungsalter und Drain-Status.
- Bei SIGTERM (Pod wird beim Rolling Update abgebaut) gilt:
    * Neue Verbindungen werden abgelehnt (HTTP 503). Kubernetes hat den Pod zu diesem
      Zeitpunkt schon aus den Service-Endpoints genommen (preStop-Pause), es kommen also
      ohnehin keine neuen mehr.
    * Laufende Sitzungen laufen normal weiter, bis sie regulaer enden (spaetestens 120 s).
    * Sobald keine Sitzung mehr offen ist, beendet sich der Prozess, und der Pod verschwindet.
    * Sicherheitsnetz: nach DRAIN_TIMEOUT_SECONDS wird hart beendet.
"""
import asyncio
import http
import json
import os
import signal
import socket
import time

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

VERSION = os.environ.get("APP_VERSION", "dev")
COLOR = os.environ.get("APP_COLOR", "gray")
POD = socket.gethostname()
PORT = int(os.environ.get("PORT", "8080"))
MAX_SESSION = float(os.environ.get("MAX_SESSION_SECONDS", "120"))
DRAIN_TIMEOUT = float(os.environ.get("DRAIN_TIMEOUT_SECONDS", "130"))
TICK = 1.0

connections = set()
state = {"draining": False, "drain_started": None, "sessions_total": 0}


def log(msg):
    print(f"{time.strftime('%H:%M:%S')} [{POD} v{VERSION}] {msg}", flush=True)


def info():
    return {"version": VERSION, "color": COLOR, "pod": POD,
            "draining": state["draining"], "connections": len(connections)}


async def handler(ws):
    started = time.monotonic()
    device = ws.request.headers.get("X-Device-ID", "?")
    connections.add(ws)
    state["sessions_total"] += 1
    log(f"verbunden: {device} (offen: {len(connections)})")
    reason = "client"
    try:
        await ws.send(json.dumps({"type": "hello", **info(), "max_session": MAX_SESSION}))
        while True:
            age = time.monotonic() - started
            if age >= MAX_SESSION:
                reason = "max-lifetime"
                await ws.close(1000, "max-lifetime")
                break
            await ws.send(json.dumps({"type": "tick", **info(), "age": round(age, 1)}))
            await asyncio.sleep(min(TICK, MAX_SESSION - age))
    except ConnectionClosed:
        pass
    finally:
        connections.discard(ws)
        log(f"beendet: {device} nach {time.monotonic() - started:.0f}s ({reason}, offen: {len(connections)})")


def process_request(connection, request):
    # Normale HTTP-Anfragen (Probes, Status) vor dem WebSocket-Handshake beantworten
    if request.path == "/healthz":
        return connection.respond(http.HTTPStatus.OK, "ok\n")
    if request.path == "/ready":
        if state["draining"]:
            return connection.respond(http.HTTPStatus.SERVICE_UNAVAILABLE, "draining\n")
        return connection.respond(http.HTTPStatus.OK, "ready\n")
    if request.path == "/status":
        return connection.respond(http.HTTPStatus.OK, json.dumps(info()) + "\n")
    if state["draining"]:
        # Kein neuer WebSocket auf einem Pod, der gerade abgebaut wird
        return connection.respond(http.HTTPStatus.SERVICE_UNAVAILABLE, "draining\n")
    return None  # -> WebSocket-Handshake


async def main():
    loop = asyncio.get_running_loop()
    stop = loop.create_future()
    loop.add_signal_handler(signal.SIGTERM, lambda: stop.done() or stop.set_result("SIGTERM"))
    loop.add_signal_handler(signal.SIGINT, lambda: stop.done() or stop.set_result("SIGINT"))

    async with serve(handler, "0.0.0.0", PORT, process_request=process_request, ping_interval=20):
        log(f"bereit auf Port {PORT}, max. Sitzung {MAX_SESSION:.0f}s")
        sig = await stop

        state["draining"] = True
        state["drain_started"] = time.monotonic()
        deadline = state["drain_started"] + DRAIN_TIMEOUT
        log(f"{sig}: Drain startet, {len(connections)} offene Sitzung(en) laufen aus")
        last = None
        while connections and time.monotonic() < deadline:
            if len(connections) != last:
                last = len(connections)
                log(f"Drain: noch {last} Sitzung(en), {deadline - time.monotonic():.0f}s bis Timeout")
            await asyncio.sleep(1)
        if connections:
            log(f"Drain-Timeout: {len(connections)} Sitzung(en) werden geschlossen")
        else:
            log(f"Drain fertig nach {time.monotonic() - state['drain_started']:.0f}s, alle Sitzungen regulaer beendet")
    log("Prozess endet, Pod kann abgebaut werden")


if __name__ == "__main__":
    asyncio.run(main())
