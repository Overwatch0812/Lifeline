"""
Rescue-team SMS (Vonage SMS API): every new field report goes to the rescue team's phone(s) as soon as
it has its rating:

    LifeLine CRITICAL report B313-165
    AI reading: fire, 2 people trapped at building 4
    Message: "Fire in building 4, two people trapped"
    Map: https://www.google.com/maps/search/?api=1&query=52.52000,13.40500

Settings (backend/.env):
    VONAGE_API_KEY, VONAGE_API_SECRET   from the Vonage dashboard (SECRET: never commit .env)
    VONAGE_FROM                         sender: a Vonage number, or up to 11 letters/digits ("LifeLine")
    RESCUE_SMS_TO                       the rescue team's number(s), international format, comma separated
    RESCUE_SMS_MIN_URGENCY              0-3: only send reports at least this urgent (default 0 = all)
    RESCUE_SMS_PER_MIN                  at most this many SMS per minute (default 10): a flood of
                                        reports cannot run up the bill; skipped ones are logged

Sending needs internet on the laptop (e.g. a phone's tethering). Without it the SMS is retried a few
times, then logged as failed (Trace shows it); the report itself is on the dashboard either way.
Never raises into the caller: notify() only queues the work.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import history

API_URL = "https://rest.nexmo.com/sms/json"      # fixed: the secret is only ever sent to Vonage
TIMEOUT_S = 15
RETRY_DELAYS_S = (5, 30)                          # after a network error; a Vonage refusal is final
LEVEL = ("LOW", "MEDIUM", "HIGH", "CRITICAL")

API_KEY = os.environ.get("VONAGE_API_KEY", "").strip()
API_SECRET = os.environ.get("VONAGE_API_SECRET", "").strip()
SENDER = os.environ.get("VONAGE_FROM", "").strip() or "LifeLine"


def _numbers(raw: str) -> list[str]:
    """'+49 151 2345-6789, +91...' -> ['4915123456789', '91...'] (Vonage wants digits only)."""
    out = []
    for part in raw.split(","):
        digits = re.sub(r"[\s\-().]", "", part).lstrip("+")
        if re.fullmatch(r"\d{7,15}", digits):
            out.append(digits)
        elif part.strip():
            print(f"SMS: ignoring RESCUE_SMS_TO entry that is not a phone number: {part.strip()!r}")
    return out


def _int_env(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(os.environ.get(name, default))))
    except ValueError:
        return default


TO = _numbers(os.environ.get("RESCUE_SMS_TO", ""))
MIN_URGENCY = _int_env("RESCUE_SMS_MIN_URGENCY", 0, 0, 3)
PER_MIN = _int_env("RESCUE_SMS_PER_MIN", 10, 1, 1000)

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sms")
_sent_at: deque[float] = deque()
_rate_lock = threading.Lock()


def enabled() -> bool:
    return bool(API_KEY and API_SECRET and TO)


def status() -> str:
    if not enabled():
        missing = [n for n, v in (("VONAGE_API_KEY", API_KEY), ("VONAGE_API_SECRET", API_SECRET),
                                  ("RESCUE_SMS_TO", TO)) if not v]
        return f"not configured (set {', '.join(missing)} in backend/.env)"
    floor = "" if MIN_URGENCY == 0 else f", {LEVEL[MIN_URGENCY].lower()} and above"
    return f"to {len(TO)} rescue number(s) via Vonage{floor}"


def mask(number: str) -> str:
    return "…" + number[-4:]


def maps_link(lat: float | None, lon: float | None) -> str | None:
    if lat is None or lon is None:
        return None
    return f"https://www.google.com/maps/search/?api=1&query={lat:.5f},{lon:.5f}"


def compose(report_id: str, text: str, lat: float | None, lon: float | None, rating: dict) -> str:
    urgency = max(0, min(3, int(rating.get("urgency") or 0)))
    category = str(rating.get("category") or "other")
    summary = " ".join(str(rating.get("summary") or "").split()).replace(" · ", ", ").replace("·", ",")
    if rating.get("source") == "ai":
        reading = f"AI reading: {category}" + (f", {summary}" if summary else "")
    else:   # the keyword fallback is not AI: say so, like the dashboard does
        reading = f"Keyword guess (AI not available): {category}"
    link = maps_link(lat, lon)
    lines = [
        f"LifeLine {LEVEL[urgency]} report {report_id}",
        reading[:200],
        f'Message: "{" ".join(text.split())[:300]}"',
        f"Map: {link}" if link else "Map: no GPS position in the report",
    ]
    return "\n".join(lines)


def _gsm_safe(text: str) -> bool:
    """Plain text SMS fits 160 chars per part; anything else (Hindi, emoji, ...) must go as unicode."""
    return all(c == "\n" or (" " <= c <= "~" and c != "`") for c in text)


def _send_one(to: str, text: str) -> dict:
    body = urllib.parse.urlencode({
        "api_key": API_KEY, "api_secret": API_SECRET, "from": SENDER, "to": to, "text": text,
        "type": "text" if _gsm_safe(text) else "unicode",
    }).encode()
    req = urllib.request.Request(API_URL, body, {"Content-Type": "application/x-www-form-urlencoded",
                                                 "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return json.load(r)


class Refused(Exception):
    """Vonage answered but did not send (bad number, no credit, wrong key...). Retrying will not help."""


def _deliver(to: str, text: str) -> dict:
    last_error: Exception | None = None
    for attempt, delay in enumerate((0, *RETRY_DELAYS_S)):
        if delay:
            time.sleep(delay)
        try:
            res = _send_one(to, text)
        except (OSError, ValueError) as e:     # no internet, timeout, 5xx, garbled answer: try again
            last_error = e
            continue
        parts = res.get("messages") or []
        bad = [p for p in parts if str(p.get("status")) != "0"]
        if not parts or bad:
            p = bad[0] if bad else {}
            raise Refused(f"Vonage status {p.get('status', '?')}: {p.get('error-text', 'no answer')}"[:200])
        return {"parts": len(parts), "attempts": attempt + 1,
                "message_ids": [p.get("message-id") for p in parts]}
    raise ConnectionError(f"{type(last_error).__name__}: {last_error}"[:200])


def _rate_ok() -> bool:
    now = time.time()
    with _rate_lock:
        while _sent_at and now - _sent_at[0] > 60:
            _sent_at.popleft()
        if len(_sent_at) >= PER_MIN:
            return False
        _sent_at.append(now)
        return True


def _job(report_id: str, text: str) -> None:
    for to in TO:
        if not _rate_ok():
            history.record("sms_skipped", id=report_id, to=mask(to), reason=f"more than {PER_MIN} SMS a minute")
            continue
        try:
            info = _deliver(to, text)
            history.record("sms_sent", id=report_id, to=mask(to), **info)
        except Exception as e:
            history.record("sms_failed", id=report_id, to=mask(to), reason=str(e)[:200])


def notify(report_id: str, text: str, lat: float | None, lon: float | None, rating: dict) -> bool:
    """Queue the rescue-team SMS for one new, rated report. True when it was queued."""
    if not enabled():
        return False
    if int(rating.get("urgency") or 0) < MIN_URGENCY:
        history.record("sms_skipped", id=report_id, reason=f"below {LEVEL[MIN_URGENCY].lower()} urgency")
        return False
    _pool.submit(_job, report_id, compose(report_id, text, lat, lon, rating))
    return True


def send_test() -> str:
    """Queue a test SMS to every rescue number (dashboard: check the setup before a real report)."""
    if not enabled():
        raise RuntimeError(status())
    _pool.submit(_job, "sms-test", "LifeLine test: rescue-team SMS from the command post works.")
    return f"test SMS queued to {', '.join(mask(t) for t in TO)}"
