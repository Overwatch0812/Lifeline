"""
Tiny stand-in for the laptop backend: prints everything the gateway phone forwards from the mesh.

Implements contract 4 just enough for testing:
  POST /gateway/ingest   body {"message": "M|..."} (or the raw line)  -> printed, 200
  GET  /gateway/outbox   -> {"warnings": ["W|..."]}  warnings queued on the laptop
  POST /test/warn        body {"text": "...", "hazard": "...", "severity": "..."} -> queue a warning
                         (used by tools/send_warning.py)

Usage (gateway phone on USB):
  adb -s <SERIAL> reverse tcp:8000 tcp:8000
  python tools/gateway_monitor.py [--token SECRET] [--port 8000] [--no-heartbeats]

Send a warning laptop -> mesh: type a line in this window and press Enter,
or from another terminal:  python tools/send_warning.py "Flood – move to high ground"

On the gateway phone: switch "Gateway mode" ON and type the same token (any text if --token is not set).
NOTE: warnings are UNSIGNED test warnings (signature "UNSIGNED-TEST"); the real backend signs them.
"""
import argparse
import json
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ARGS = None
TYPES = {"M": "REPORT", "A": "ACK", "H": "HEARTBEAT", "W": "WARNING"}

# Warnings waiting for the gateway. Each stays in the outbox for OUTBOX_KEEP_S so a gateway that
# polls late still gets it; the mesh seen-set drops the repeats.
OUTBOX_KEEP_S = 60
outbox: list[tuple[float, str]] = []
outbox_lock = threading.Lock()
warn_counter = 0


def clean(text: str) -> str:
    """'|' separates fields in the mesh format, so it can never appear inside one."""
    return " ".join(text.replace("|", "/").split())[:200]


def make_warning(text: str, hazard: str = "ALERT", severity: str = "high",
                 lat: float = 52.52, lon: float = 13.405, radius_m: int = 5000) -> str:
    """W|id|hops|issued|expires|speakAt|lat,lon,radius|hazard|action|severity|signature"""
    global warn_counter
    warn_counter += 1
    now_s = int(time.time())
    wid = f"LAPTOP-{now_s}-{warn_counter}"
    return (f"W|{wid}|5|{now_s}|{now_s + 3600}|{now_s}|{lat:.5f},{lon:.5f},{radius_m}|"
            f"{clean(hazard) or 'ALERT'}|{clean(text)}|{clean(severity) or 'high'}|UNSIGNED-TEST")


def queue_warning(line: str) -> None:
    with outbox_lock:
        outbox.append((time.time(), line))
    out(f"[{now()}] QUEUED    {line}\n           waiting for the gateway phone to pick it up (every 3 s)…")


def pending_warnings() -> list[str]:
    cutoff = time.time() - OUTBOX_KEEP_S
    with outbox_lock:
        outbox[:] = [(t, w) for t, w in outbox if t >= cutoff]
        return [w for _, w in outbox]


delivered: set[str] = set()


def now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def out(text: str) -> None:
    print(text, flush=True)


def describe(line: str) -> str:
    """Turn a mesh line into something readable. Format: see app/.../Protocol.kt."""
    p = line.split("|")
    kind = TYPES.get(p[0], p[0])
    try:
        if p[0] == "M":  # M|id|hops|time|lat,lon|text
            _, mid, hops, t, latlon, text = line.split("|", 5)
            sent = datetime.fromtimestamp(int(t)).strftime("%H:%M:%S")
            return (f"[{now()}] {kind:<9} from {mid.split('-')[0]}  id={mid}  hops_left={hops}  "
                    f"sent={sent}  at={latlon}\n           text: {text}")
        if p[0] == "H":  # H|id|hops|deviceId|time|battery|peers
            return (f"[{now()}] {kind:<9} phone={p[3]}  battery={p[5]}%  peers={p[6]}  "
                    f"hops_left={p[2]}")
        if p[0] == "A":  # A|id|hops|warningId|deviceId|time
            return f"[{now()}] {kind:<9} phone={p[4]} heard warning {p[3]}"
    except (IndexError, ValueError):
        pass
    return f"[{now()}] {kind:<9} {line}"


class Handler(BaseHTTPRequestHandler):
    def _token_ok(self) -> bool:
        if not ARGS.token:
            return True
        return self.headers.get("X-Gateway-Token", "").strip() == ARGS.token

    def _send(self, code: int, obj) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/test/warn":
            if self.client_address[0] != "127.0.0.1":
                return self._send(403, {"error": "local only"})
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)).decode("utf-8", "replace")
            try:
                req = json.loads(raw)
            except json.JSONDecodeError:
                return self._send(400, {"error": "send JSON"})
            if not str(req.get("text", "")).strip():
                return self._send(400, {"error": "text is empty"})
            line = make_warning(str(req["text"]), str(req.get("hazard", "ALERT")),
                                str(req.get("severity", "high")))
            queue_warning(line)
            return self._send(200, {"queued": line})
        if self.path != "/gateway/ingest":
            return self._send(404, {"error": "not found"})
        if not self._token_ok():
            out(f"[{now()}] REJECTED  wrong token from gateway")
            return self._send(401, {"error": "bad token"})
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)).decode("utf-8", "replace")
        try:
            line = json.loads(raw).get("message", "")
        except (json.JSONDecodeError, AttributeError):
            line = raw
        line = line.strip()
        if not (ARGS.no_heartbeats and line.startswith("H|")):
            out(describe(line))
        self._send(200, {"ok": True})

    def do_GET(self):
        if self.path != "/gateway/outbox":
            return self._send(404, {"error": "not found"})
        if not self._token_ok():
            return self._send(401, {"error": "bad token"})
        warnings = pending_warnings()
        for w in warnings:
            wid = w.split("|")[1]
            if wid not in delivered:
                delivered.add(wid)
                out(f"[{now()}] PICKED UP {wid} by the gateway phone -> going into the mesh")
        self._send(200, {"warnings": warnings})

    def log_message(self, *_):  # silence the default per-request access log
        pass


def read_keyboard() -> None:
    """Every line typed in this window becomes a warning."""
    for text in sys.stdin:
        if text.strip():
            queue_warning(make_warning(text))


def main() -> None:
    global ARGS
    ap = argparse.ArgumentParser(description="Print what the Lifeline gateway phone forwards.")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--token", default="", help="require this X-Gateway-Token (default: accept any)")
    ap.add_argument("--no-heartbeats", action="store_true", help="hide H heartbeat lines")
    ARGS = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # message text can be any language
    except AttributeError:
        pass
    server = ThreadingHTTPServer(("127.0.0.1", ARGS.port), Handler)
    out(f"[{now()}] gateway monitor listening on 127.0.0.1:{ARGS.port}"
        f"  (token {'required' if ARGS.token else 'not checked'})")
    if sys.stdin and sys.stdin.isatty():
        out(f"[{now()}] type a warning and press Enter to send it into the mesh")
        threading.Thread(target=read_keyboard, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
