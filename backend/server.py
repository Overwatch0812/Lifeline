"""
LifeLine command-post backend (FastAPI). Runs on the coordinator's laptop, no internet needed.

  Gateway phone  --USB / adb reverse-->  /gateway/ingest  (reports, acks, heartbeats from the mesh)
                                         /gateway/outbox  (warnings going into the mesh)
  Dashboard (browser, http://127.0.0.1:8000)  -->  /api/*

Run:   start.ps1  (or npm run dev) from the project folder: venv, packages, .env, USB link, server.
Env:   backend/.env (copy of .env.example; real shell variables win):
       LIFELINE_GATEWAY_TOKEN   token the gateway phone must send (empty = accept any; dev only)
       LIFELINE_DATA_DIR        where the database and event log live (default backend/data)
       DISTILL_URL              the distill model API (see ai.py)

Roadmap (one step at a time):
  1. dashboard layout + live state in SQLite          <- this step
  2. distill model via API (ai.py), Gemma briefing
  3. ClickHouse history (history.py) + Trace button
  4. Ed25519 signing of warnings (protocol.Warning.signature) + verification on the phones
  5. map
"""
from __future__ import annotations

import env

env.load()   # before the modules below read their settings

import hmac
from collections import defaultdict, deque
from urllib.parse import urlsplit
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import ai
import briefing
import ipaddress
import phone_auth
import threading
import tls
import db
import history
import protocol
import signing
import sms          # rescue-team SMS through Vonage (sms.py)

HERE = Path(__file__).parent
RECORDINGS = HERE / "recordings"           # Gradium announcement recordings (.mp3/.wav/.ogg)
GATEWAY_TOKEN = os.environ.get("LIFELINE_GATEWAY_TOKEN", "").strip()
OUTBOX_KEEP_S = 60        # a warning stays in the outbox this long; phones drop repeats (seen-set)
GATEWAY_ONLINE_S = 10     # gateway polls every 3 s; silent longer than this = offline

app = FastAPI(title="LifeLine command post", docs_url="/docs")

# The gateway phone may reach this laptop over Wi-Fi (the laptop's hotspot), so the backend listens on
# the network. Only the gateway endpoints (token protected) answer other devices: the dashboard, its
# API (warnings, clear data, ...) and /docs answer ONLY this laptop. adb reverse (USB) counts as local.
HOST = os.environ.get("LIFELINE_HOST", "0.0.0.0")        # where the HTTPS gateway listens
GATEWAY_TLS_PORT = int(os.environ.get("LIFELINE_GATEWAY_PORT", "8443"))
LOCAL_CLIENTS = {h.strip() for h in os.environ.get("LIFELINE_LOCAL_CLIENTS", "127.0.0.1,::1,localhost").split(",") if h.strip()}


@app.middleware("http")
async def dashboard_only_on_this_laptop(request, call_next):
    host = request.client.host if request.client else ""
    if host not in LOCAL_CLIENTS:
        if not request.url.path.startswith("/gateway/"):
            return JSONResponse({"detail": "the dashboard only works on the command-post laptop"}, 403)
        if not GATEWAY_TOKEN:
            return JSONResponse({"detail": "set LIFELINE_GATEWAY_TOKEN to use the gateway over Wi-Fi"}, 403)
    return await call_next(request)


@app.middleware("http")
async def no_stale_dashboard(request, call_next):
    """Make browsers re-check dashboard files on each load, so an edit shows after a plain refresh."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# Content Security Policy: the dashboard may only run its OWN scripts and styles (no inline code, no
# eval) and talk only to this backend, plus OpenStreetMap for map tiles. Even if a field report
# smuggled in markup, the browser would refuse to run it. default-src 'none' is the fallback for
# every directive not listed. /docs (FastAPI's API page) loads its own CDN files, so it is left out.
CSP = "; ".join([
    "default-src 'none'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data: https://tile.openstreetmap.org",
    "connect-src 'self' https://tile.openstreetmap.org",
    "font-src 'self'",
    "media-src 'self'",
    "worker-src 'self'",
    "manifest-src 'self'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "object-src 'none'",
])


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    if not (request.url.path.startswith("/docs") or request.url.path == "/openapi.json"):
        response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    return response


# ---------------------------------------------------------------- access control and limits
# Host check: the backend is reached as 127.0.0.1 / localhost (dashboard) or by IP address (gateway
# over Wi-Fi). A DOMAIN name in Host means DNS rebinding: a web page pointing its own domain at
# 127.0.0.1 to reach this API from the user's browser. Refused.
def _host_ok(host_header: str) -> bool:
    host = urlsplit(f"//{host_header}").hostname or ""
    if host == "localhost" or host == "testserver":          # testserver: FastAPI's test client
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


# Cross-site requests: a page on another site must not be able to make the browser call this API
# (send a warning, clear data). Browsers mark them with Origin / Sec-Fetch-Site.
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_BODY = {"/gateway/": 16 * 1024}       # one mesh line is at most a few hundred bytes
MAX_BODY_DEFAULT = 64 * 1024
RATE_PER_S, RATE_BURST = 50, 400          # gateway requests per client (a full queue flushes fast)
_buckets: dict[str, list[float]] = defaultdict(lambda: [RATE_BURST, time.monotonic()])
_bucket_lock = threading.Lock()


def _rate_ok(client: str) -> bool:
    with _bucket_lock:
        b = _buckets[client]
        now = time.monotonic()
        b[0] = min(RATE_BURST, b[0] + (now - b[1]) * RATE_PER_S)
        b[1] = now
        if b[0] < 1:
            return False
        b[0] -= 1
        if len(_buckets) > 10_000:        # bounded: forget idle clients
            _buckets.clear()
        return True


@app.middleware("http")
async def access_and_limits(request, call_next):
    if not _host_ok(request.headers.get("host", "")):
        return JSONResponse({"detail": "bad Host header"}, 400)
    if request.method not in SAFE_METHODS:
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "cross-site request refused"}, 403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "cross-site request refused"}, 403)
    limit = next((n for p, n in MAX_BODY.items() if request.url.path.startswith(p)), MAX_BODY_DEFAULT)
    try:
        if int(request.headers.get("content-length") or 0) > limit:
            return JSONResponse({"detail": "request too large"}, 413)
    except ValueError:
        return JSONResponse({"detail": "bad Content-Length"}, 400)
    if request.url.path.startswith("/gateway/"):
        if not _rate_ok(request.client.host if request.client else "?"):
            return JSONResponse({"detail": "too many requests, slow down"}, 429, headers={"Retry-After": "2"})
    return await call_next(request)


ai_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ai")
AI_QUEUE_MAX = 30                         # more waiting reports than this: keyword guess right away
_ai_waiting = 0
_ai_lock = threading.Lock()


# ----------------------------------------------------------------------------- gateway (phone)

def _check_token(request: Request) -> None:
    if not GATEWAY_TOKEN:
        # No open mode: without a token anyone on the network could feed the dashboard.
        raise HTTPException(503, "gateway token not set: set LIFELINE_GATEWAY_TOKEN in backend/.env")
    sent = request.headers.get("X-Gateway-Token", "").strip()
    if not hmac.compare_digest(sent.encode(), GATEWAY_TOKEN.encode()):
        raise HTTPException(401, "bad gateway token")


@app.post("/gateway/ingest")
async def gateway_ingest(request: Request):
    """One mesh line from the gateway phone. Body {"message": "M|..."} or the raw line."""
    _check_token(request)
    data = await request.body()
    if len(data) > MAX_BODY["/gateway/"]:
        raise HTTPException(413, "request too large")
    body = data.decode("utf-8", "replace").strip()
    raw = body
    if body.startswith("{"):
        try:
            import json
            raw = str(json.loads(body).get("message", ""))
        except ValueError:
            raise HTTPException(400, "invalid JSON")
    try:
        m = protocol.parse(raw)
    except protocol.BadLine as e:
        history.record("bad_line", detail=str(e), raw=raw[:200])
        raise HTTPException(400, f"bad mesh line: {e}")

    if m.type in phone_auth.SIGNED_TYPES:
        try:
            m = phone_auth.verify(m)          # from here on: authentic, key and signature removed
        except phone_auth.Rejected as e:
            history.record("unauthentic", id=m.id, type=m.type, reason=str(e))
            raise HTTPException(e.status, str(e))
        except protocol.BadLine as e:
            history.record("bad_line", detail=str(e), raw=raw[:200])
            raise HTTPException(400, f"bad mesh line: {e}")

    now = db.now()
    if m.type == "M":
        return _ingest_report(m, now)
    if m.type == "H":   # H|id|hops|deviceId|time|battery|peers[|lat,lon,accuracy]
        phone, battery, peers = m.fields[0], _int(m.fields[2]), _int(m.fields[3])
        db.x("INSERT INTO phones (phone, battery, peers, last_seen) VALUES (?,?,?,?) ON CONFLICT(phone) DO UPDATE SET "
             "battery=excluded.battery, peers=excluded.peers, last_seen=excluded.last_seen",
             (phone, battery, peers, now))
        pos = protocol.lat_lon(m.fields[4]) if len(m.fields) > 4 else None
        if pos:   # no fix yet -> keep the last known position (the dashboard shows how old it is)
            sent = _int(m.fields[1]) or now
            db.x("UPDATE phones SET lat=?, lon=?, accuracy_m=?, located_at=? WHERE phone=? "
                 "AND (located_at IS NULL OR located_at <= ?)", (pos[0], pos[1], pos[2], sent, phone, sent))
        history.record("heartbeat", id=m.id, phone=phone, battery=battery, peers=peers, hops_left=m.hops,
                       lat=pos[0] if pos else None, lon=pos[1] if pos else None)
        return {"ok": True}
    if m.type == "A":   # A|id|hops|warningId|deviceId|time
        warning_id, phone = m.fields[0], m.fields[1]
        new = db.x("INSERT OR IGNORE INTO acks VALUES (?,?,?)", (warning_id, phone, now))
        history.record("ack_received", id=m.id, warning_id=warning_id, phone=phone,
                       hops_left=m.hops, new=bool(new))
        return {"ok": True, "new": bool(new)}
    return {"ok": True, "ignored": "W lines are never accepted from the mesh"}


def _ingest_report(m: protocol.MeshLine, now: int) -> dict:
    r = protocol.as_report(m)
    new = db.x(
        "INSERT OR IGNORE INTO incidents (id, phone, text, lat, lon, sent_at, received_at, hops_left, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (r.id, r.phone, r.text, r.lat, r.lon, r.sent_at, now, r.hops_left, now))
    db.x("INSERT INTO phones (phone, last_seen) VALUES (?,?) "
         "ON CONFLICT(phone) DO UPDATE SET last_seen=excluded.last_seen", (r.phone, now))
    if not new:
        # Same report again (catch-up after a reconnect / gateway restart): keep the first copy.
        history.record("duplicate", id=r.id, hops_left=r.hops_left)
        return {"ok": True, "new": False}
    history.record("report_received", id=r.id, phone=r.phone, sent_at=r.sent_at, received_at=now,
                   delivery_s=now - r.sent_at, hops_left=r.hops_left,
                   relays=protocol.START_HOPS - r.hops_left, lat=r.lat, lon=r.lon, text=r.text)
    global _ai_waiting
    with _ai_lock:
        busy = _ai_waiting >= AI_QUEUE_MAX
        if not busy:
            _ai_waiting += 1
    if busy:                          # flood: never queue without limit, rate it right away
        _store_rating(r, {**ai._keywords(r.text), "summary": "AI busy (too many reports); keyword guess"})
    else:
        ai_pool.submit(_analyze, r)   # never block the gateway on the model
    return {"ok": True, "new": True}


def _analyze(r: protocol.Report) -> None:
    global _ai_waiting
    try:
        _store_rating(r, ai.analyze(r.id, r.text, r.lat, r.lon))
    finally:
        with _ai_lock:
            _ai_waiting -= 1


def _store_rating(r: protocol.Report, res: dict) -> None:
    db.x("UPDATE incidents SET urgency=?, urgency_src=?, ai_category=?, ai_summary=?, ai_raw=?, updated_at=? "
         "WHERE id=?",
         (res["urgency"], res["source"], res["category"], res["summary"], res["raw"], db.now(), r.id))
    # Vonage: send the report to the rescue team's phone now that it has its urgency and AI reading.
    # Runs once per report (duplicates never reach this point) and only queues the SMS: never blocks.
    sms.notify(r.id, r.text, r.lat, r.lon, res)


@app.get("/gateway/outbox")
def gateway_outbox(request: Request):
    """Warnings for the gateway phone to inject into the mesh (polled every 3 s)."""
    _check_token(request)
    now = db.now()
    db.x("INSERT OR REPLACE INTO meta VALUES ('gateway_last_poll', ?)", (str(now),))
    rows = db.q("SELECT id, line, picked_up_at FROM warnings WHERE created_at >= ? AND expires_at > ?",
                (now - OUTBOX_KEEP_S, now))
    for w in rows:
        if w["picked_up_at"] is None:
            db.x("UPDATE warnings SET picked_up_at=? WHERE id=?", (now, w["id"]))
            history.record("warning_picked_up", warning_id=w["id"], at=now)
    return {"warnings": [w["line"] for w in rows]}


# ----------------------------------------------------------------------------- dashboard API

@app.get("/api/state")
def state():
    now = db.now()
    last_poll = db.q("SELECT v FROM meta WHERE k='gateway_last_poll'")
    last_poll = int(last_poll[0]["v"]) if last_poll else None
    incidents = db.q(
        "SELECT * FROM incidents ORDER BY (status='resolved'), urgency DESC, received_at DESC LIMIT 300")
    warnings = db.q(
        "SELECT w.*, (SELECT COUNT(*) FROM acks a WHERE a.warning_id=w.id) AS confirmed "
        "FROM warnings w ORDER BY created_at DESC LIMIT 50")
    phones = db.q("SELECT p.*, (k.pubkey IS NOT NULL) AS verified FROM phones p "
                  "LEFT JOIN phone_keys k ON k.phone = p.phone ORDER BY p.last_seen DESC")
    return {
        "now": now,
        "gateway": {"online": last_poll is not None and now - last_poll <= GATEWAY_ONLINE_S,
                    "last_poll": last_poll},
        "ai": ai.status(),
        "sms": sms.status(),          # Vonage SMS on/off: the dashboard's "Rescue SMS" dot
        "phones": phones,
        "phones_active": sum(1 for p in phones if now - p["last_seen"] <= 180),
        "incidents": incidents,
        "warnings": warnings,
    }


class StatusUpdate(BaseModel):
    status: Literal["new", "acknowledged", "dispatched", "resolved"]


@app.patch("/api/incidents/{incident_id}")
def set_status(incident_id: str, body: StatusUpdate):
    if not db.x("UPDATE incidents SET status=?, updated_at=? WHERE id=?", (body.status, db.now(), incident_id)):
        raise HTTPException(404, "no such incident")
    history.record("incident_status", id=incident_id, status=body.status)
    return {"ok": True}


class NewWarning(BaseModel):
    hazard: str = Field(min_length=1, max_length=40)
    action: str = Field(min_length=1, max_length=200)
    severity: Literal["low", "medium", "high", "critical"] = "high"
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    radius_m: int = Field(default=2000, ge=50, le=100_000)


@app.post("/api/warnings")
def create_warning(body: NewWarning):
    w = protocol.Warning(id=db.next_warning_id(), hazard=body.hazard, action=body.action,
                         severity=body.severity, lat=body.lat, lon=body.lon, radius_m=body.radius_m)
    # Phones drop any warning whose Ed25519 signature does not match the key built into the app.
    w.signature = signing.sign(w.signed_part())
    line = w.line()
    db.x("INSERT INTO warnings (id, hazard, action, severity, lat, lon, radius_m, line, created_at, expires_at) "
         "VALUES (?,?,?,?,?,?,?,?,?,?)",
         (w.id, protocol.clean(w.hazard, 40), protocol.clean(w.action), w.severity, w.lat, w.lon,
          w.radius_m, line, w.issued_at, w.issued_at + w.ttl_s))
    history.record("warning_created", warning_id=w.id, hazard=w.hazard, action=w.action,
                   severity=w.severity, lat=w.lat, lon=w.lon, radius_m=w.radius_m)
    return {"ok": True, "id": w.id, "line": line}


TEMPLATE_SRC = "template (Gemma not running)"
GEMMA_SRC = "Gemma (check against the reports)"


@app.get("/api/briefing")
def briefing_json():
    """The whole briefing at once. The dashboard uses /api/briefing/stream (shows text as it comes).
    Gemma keeps running (start.ps1 starts it with the backend); this only asks it."""
    s = state()
    f = briefing.facts(s)
    try:
        text, secs = briefing.write(f)
        if text:
            history.record("briefing", source="gemma", seconds=round(secs, 1))
            return {"source": GEMMA_SRC, "text": text}
    except Exception as e:
        history.record("briefing_failed", detail=f"{type(e).__name__}: {e}"[:200])
    return {"source": TEMPLATE_SRC, "text": briefing.template(s)}


@app.get("/api/briefing/stream")
def briefing_stream():
    """Plain-text stream: Gemma's words as they are written. Header X-Briefing-Source says who wrote it.
    An unchanged picture comes from the cache; Gemma not running -> the template."""
    s = state()
    f = briefing.facts(s)
    hit = briefing.cached(f)
    if hit:
        return StreamingResponse(iter([hit]), media_type="text/plain; charset=utf-8",
                                 headers={"X-Briefing-Source": GEMMA_SRC, "X-Briefing-Cached": "1"})
    try:
        pieces = briefing.stream(f)            # connects now: a dead model fails here, not mid-stream
    except Exception as e:
        history.record("briefing_failed", detail=f"{type(e).__name__}: {e}"[:200])
        return StreamingResponse(iter([briefing.template(s)]), media_type="text/plain; charset=utf-8",
                                 headers={"X-Briefing-Source": TEMPLATE_SRC})

    def body():
        t0 = time.time()
        try:
            yield from pieces
            history.record("briefing", source="gemma", seconds=round(time.time() - t0, 1))
        except Exception as e:
            history.record("briefing_failed", detail=f"{type(e).__name__}: {e}"[:200])
            yield "\n\n[The model stopped. Write the briefing again, or read the reports directly.]"

    return StreamingResponse(body(), media_type="text/plain; charset=utf-8",
                             headers={"X-Briefing-Source": GEMMA_SRC, "Cache-Control": "no-store"})


@app.post("/api/phones/{phone}/forget-key")
def forget_phone_key(phone: str):
    """A reinstalled app has a new key: forget the old one so the phone is accepted again."""
    if not phone_auth.PHONE_ID.match(phone):
        raise HTTPException(422, "not a phone id")
    forgotten = phone_auth.forget(phone)
    history.record("phone_key_forgotten", phone=phone, existed=forgotten)
    return {"ok": True, "forgotten": forgotten}


class ClearData(BaseModel):
    confirm: Literal["CLEAR"]   # guards against an accidental call


@app.post("/api/clear-data")
def clear_data(body: ClearData):
    """Dashboard "Clear test data": empty reports, warnings and confirmations.

    Connected phones are kept: they are live state, not test data. The warning counter is kept on
    purpose: phones remember warning ids they have seen, so a new CP-1 after a reset would be
    dropped by the mesh as a repeat. The event log is archived, not lost.
    """
    counts = {t: db.q(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"] for t in db.CLEARABLE}
    db.clear_live_data()
    archived = history.archive()
    history.record("data_cleared", **counts, archived_log=archived)
    return {"ok": True, "cleared": counts, "archived_log": archived}


@app.post("/api/sms/test")
def sms_test():
    """Send a test SMS to the rescue team's number(s) to check the Vonage setup.

    PowerShell:  Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/sms/test
    The answer only says it was queued; /api/trace/sms-test shows whether Vonage sent it.
    503 = SMS is not configured (key, secret or rescue number missing in backend/.env).
    """
    try:
        return {"ok": True, "detail": sms.send_test()}
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.get("/api/public-key")
def public_key():
    """The key the phones check warnings with. The app shows the same fingerprint if it matches."""
    return {"public_key": signing.public_key_b64(), "fingerprint": signing.fingerprint()}


@app.get("/api/recordings")
def recordings():
    RECORDINGS.mkdir(exist_ok=True)
    files = sorted(p.name for p in RECORDINGS.iterdir() if p.suffix.lower() in {".mp3", ".wav", ".ogg", ".m4a"})
    return {"files": files}


@app.get("/api/trace/{msg_id}")
def trace(msg_id: str):
    """Every recorded event about one message (Trace button). Step 3 reads this from ClickHouse."""
    return {"id": msg_id, "events": history.for_message(msg_id)}


def _int(v: str) -> int | None:
    try:
        return int(v)
    except ValueError:
        return None


# ----------------------------------------------------------------------------- static files

RECORDINGS.mkdir(exist_ok=True)
app.mount("/recordings", StaticFiles(directory=RECORDINGS), name="recordings")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.get("/sw.js")
def service_worker():
    """Keeps the street-map tiles the browser has shown, so the map still works offline (static/sw.js).
    Served from / because a service worker only looks after pages under its own path."""
    return FileResponse(HERE / "static" / "sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/")
def index():
    return FileResponse(HERE / "static" / "index.html")


if __name__ == "__main__":
    import uvicorn
    print(f"Gateway token: {'required' if GATEWAY_TOKEN else 'NOT SET: the gateway is refused (set LIFELINE_GATEWAY_TOKEN in backend/.env)'}")
    print(f"Warning signing key: {signing.fingerprint()} (the app screen must show the same)")
    cert, key = tls.ensure()
    print(f"Gateway certificate: {tls.fingerprint()[:16]}… (the app is built with it)")
    print(f"AI: {ai.status()}")
    print(f"SMS: {sms.status()}")
    print(f"AI: briefing by Gemma at {briefing.LLAMA_URL} (template if it is not running)")
    print("Dashboard: http://127.0.0.1:8000 (this laptop only)")
    print(f"Gateway (phones): https://<this laptop>:{GATEWAY_TLS_PORT} (USB: 127.0.0.1:{GATEWAY_TLS_PORT})")

    # The gateway phone talks HTTPS (port 8443) on the network and over USB (adb reverse); the
    # dashboard is plain HTTP on 127.0.0.1 only, so it is never reachable from the network.
    gateway_server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=GATEWAY_TLS_PORT, log_level="warning",
                                                   ssl_certfile=str(cert), ssl_keyfile=str(key)))
    threading.Thread(target=gateway_server.run, name="gateway-https", daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
