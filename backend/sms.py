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

How a report becomes an SMS (the path through this file):

    server._store_rating()          the report has its urgency (AI model or keyword fallback)
      -> notify()                   switched on? urgent enough? then build the text and queue it
        -> compose()                the four lines above: urgency, AI reading, message, map link
        -> _job()  (sms thread)     once per rescue number: check the per-minute cap, then send
          -> _deliver()             call Vonage, retry on network errors, stop on a refusal
            -> _send_one()          the actual HTTPS POST to Vonage
          -> history.record()       sms_sent / sms_failed / sms_skipped (the Trace button shows it)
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

# ----------------------------------------------------------------------------- settings

# Vonage's SMS endpoint. It is a constant on purpose: the API secret is sent with every request, so
# it must only ever go to Vonage, never to an address that came from a setting or a report.
API_URL = "https://rest.nexmo.com/sms/json"
TIMEOUT_S = 15                                    # one request to Vonage may take at most this long
RETRY_DELAYS_S = (5, 30)                          # after a network error; a Vonage refusal is final
LEVEL = ("LOW", "MEDIUM", "HIGH", "CRITICAL")     # urgency 0..3, the same scale as the AI model

# The account credentials (backend/.env). Both empty = SMS switched off.
API_KEY = os.environ.get("VONAGE_API_KEY", "").strip()
API_SECRET = os.environ.get("VONAGE_API_SECRET", "").strip()
# What the rescue phone shows as the sender. Some countries (India, the US) refuse a name here and
# need a real Vonage number instead.
SENDER = os.environ.get("VONAGE_FROM", "").strip() or "LifeLine"


def _numbers(raw: str) -> list[str]:
    """'+49 151 2345-6789, +91...' -> ['4915123456789', '91...'] (Vonage wants digits only)."""
    out = []
    for part in raw.split(","):
        # Drop the usual formatting (spaces, dashes, brackets, dots) and the leading +.
        digits = re.sub(r"[\s\-().]", "", part).lstrip("+")
        # International numbers are 7 to 15 digits (E.164); anything else is a typo, not a number.
        if re.fullmatch(r"\d{7,15}", digits):
            out.append(digits)
        elif part.strip():
            print(f"SMS: ignoring RESCUE_SMS_TO entry that is not a phone number: {part.strip()!r}")
    return out


def _int_env(name: str, default: int, lo: int, hi: int) -> int:
    """A whole-number setting, kept between lo and hi; a typo falls back to the default."""
    try:
        return max(lo, min(hi, int(os.environ.get(name, default))))
    except ValueError:
        return default


TO = _numbers(os.environ.get("RESCUE_SMS_TO", ""))          # who gets the SMS (digits only)
MIN_URGENCY = _int_env("RESCUE_SMS_MIN_URGENCY", 0, 0, 3)   # quieter reports are skipped
PER_MIN = _int_env("RESCUE_SMS_PER_MIN", 10, 1, 1000)       # cost guard, see _rate_ok()

# Sending happens on these two background threads, so a slow Vonage or a missing internet
# connection never holds up the gateway phone or the AI rating.
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sms")
_sent_at: deque[float] = deque()       # times of the SMS sent in the last minute (for the cap)
_rate_lock = threading.Lock()          # both sms threads update _sent_at


# ----------------------------------------------------------------------------- status (dashboard)

def enabled() -> bool:
    """SMS is on only when the key, the secret and at least one rescue number are all set."""
    return bool(API_KEY and API_SECRET and TO)


def status() -> str:
    """One line for the startup log and the dashboard's "Rescue SMS" dot (its tooltip)."""
    if not enabled():
        missing = [n for n, v in (("VONAGE_API_KEY", API_KEY), ("VONAGE_API_SECRET", API_SECRET),
                                  ("RESCUE_SMS_TO", TO)) if not v]
        return f"not configured (set {', '.join(missing)} in backend/.env)"
    floor = "" if MIN_URGENCY == 0 else f", {LEVEL[MIN_URGENCY].lower()} and above"
    return f"to {len(TO)} rescue number(s) via Vonage{floor}"


def mask(number: str) -> str:
    """Only the last 4 digits go into the event log: enough to tell numbers apart, no more."""
    return "…" + number[-4:]


# ----------------------------------------------------------------------------- the SMS text

def maps_link(lat: float | None, lon: float | None) -> str | None:
    """A Google Maps link that opens a pin at the report's GPS position (None without a fix)."""
    if lat is None or lon is None:
        return None
    # 5 decimals = about 1 m: as exact as phone GPS gets, and short enough for an SMS.
    return f"https://www.google.com/maps/search/?api=1&query={lat:.5f},{lon:.5f}"


def compose(report_id: str, text: str, lat: float | None, lon: float | None, rating: dict) -> str:
    """The four SMS lines: urgency + report id, the AI reading, the original message, the map link."""
    urgency = max(0, min(3, int(rating.get("urgency") or 0)))
    category = str(rating.get("category") or "other")
    # The model writes its summary as "2 people · trapped · ...". The "·" is not in the plain SMS
    # alphabet and would turn the whole SMS into unicode (70 instead of 160 characters per part).
    summary = " ".join(str(rating.get("summary") or "").split()).replace(" · ", ", ").replace("·", ",")
    if rating.get("source") == "ai":
        reading = f"AI reading: {category}" + (f", {summary}" if summary else "")
    else:   # the keyword fallback is not AI: say so, like the dashboard does
        reading = f"Keyword guess (AI not available): {category}"
    link = maps_link(lat, lon)
    lines = [
        f"LifeLine {LEVEL[urgency]} report {report_id}",
        reading[:200],
        # The person's own words, unchanged except for squeezed whitespace. Phones cap reports at
        # 300 characters, so the whole message fits.
        f'Message: "{" ".join(text.split())[:300]}"',
        f"Map: {link}" if link else "Map: no GPS position in the report",
    ]
    return "\n".join(lines)


def _gsm_safe(text: str) -> bool:
    """Plain text SMS fits 160 chars per part; anything else (Hindi, emoji, ...) must go as unicode."""
    # Printable ASCII plus newlines is safe in the plain SMS alphabet (GSM-7). The backtick is not.
    return all(c == "\n" or (" " <= c <= "~" and c != "`") for c in text)


# ----------------------------------------------------------------------------- talking to Vonage

def _send_one(to: str, text: str) -> dict:
    """One HTTPS request to Vonage for one number. Returns Vonage's JSON answer as it is."""
    body = urllib.parse.urlencode({
        "api_key": API_KEY, "api_secret": API_SECRET, "from": SENDER, "to": to, "text": text,
        # "unicode" keeps Hindi and emoji readable; "text" is cheaper (more characters per part).
        "type": "text" if _gsm_safe(text) else "unicode",
    }).encode()
    # The key and secret travel in the POST body over HTTPS, never in the URL, so they do not end up
    # in proxy logs or in error messages (urllib errors show the URL only).
    req = urllib.request.Request(API_URL, body, {"Content-Type": "application/x-www-form-urlencoded",
                                                 "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return json.load(r)


class Refused(Exception):
    """Vonage answered but did not send (bad number, no credit, wrong key...). Retrying will not help."""


def _deliver(to: str, text: str) -> dict:
    """Send to one number: retry on network errors, give up at once when Vonage says no."""
    last_error: Exception | None = None
    # First try right away, then once after 5 s and once after 30 s (RETRY_DELAYS_S).
    for attempt, delay in enumerate((0, *RETRY_DELAYS_S)):
        if delay:
            time.sleep(delay)
        try:
            res = _send_one(to, text)
        except (OSError, ValueError) as e:     # no internet, timeout, 5xx, garbled answer: try again
            last_error = e
            continue
        # A long SMS is split into parts; Vonage answers with one entry per part. Status "0" means
        # that part was accepted; any other status is a refusal (e.g. 4 = bad credentials,
        # 9 = no credit, 29 = number not verified on a trial account).
        parts = res.get("messages") or []
        bad = [p for p in parts if str(p.get("status")) != "0"]
        if not parts or bad:
            p = bad[0] if bad else {}
            raise Refused(f"Vonage status {p.get('status', '?')}: {p.get('error-text', 'no answer')}"[:200])
        return {"parts": len(parts), "attempts": attempt + 1,
                "message_ids": [p.get("message-id") for p in parts]}
    # Every try failed on the network: report the last error (the caller logs it as sms_failed).
    raise ConnectionError(f"{type(last_error).__name__}: {last_error}"[:200])


def _rate_ok() -> bool:
    """Cost guard: True if one more SMS still fits in this minute's budget (RESCUE_SMS_PER_MIN)."""
    now = time.time()
    with _rate_lock:
        while _sent_at and now - _sent_at[0] > 60:      # forget sends older than a minute
            _sent_at.popleft()
        if len(_sent_at) >= PER_MIN:
            return False
        _sent_at.append(now)
        return True


def _job(report_id: str, text: str) -> None:
    """Runs on an sms thread: send one report to every rescue number and log what happened."""
    for to in TO:
        if not _rate_ok():
            history.record("sms_skipped", id=report_id, to=mask(to), reason=f"more than {PER_MIN} SMS a minute")
            continue
        try:
            info = _deliver(to, text)
            history.record("sms_sent", id=report_id, to=mask(to), **info)
        except Exception as e:
            # Logged under the report's id, so the dashboard's Trace button shows why it failed.
            history.record("sms_failed", id=report_id, to=mask(to), reason=str(e)[:200])


# ----------------------------------------------------------------------------- called by server.py

def notify(report_id: str, text: str, lat: float | None, lon: float | None, rating: dict) -> bool:
    """Queue the rescue-team SMS for one new, rated report. True when it was queued."""
    if not enabled():
        return False
    if int(rating.get("urgency") or 0) < MIN_URGENCY:
        history.record("sms_skipped", id=report_id, reason=f"below {LEVEL[MIN_URGENCY].lower()} urgency")
        return False
    # Build the text now (on the caller's thread) and hand the sending to the sms threads.
    _pool.submit(_job, report_id, compose(report_id, text, lat, lon, rating))
    return True


def send_test() -> str:
    """Queue a test SMS to every rescue number (dashboard: check the setup before a real report)."""
    if not enabled():
        raise RuntimeError(status())
    # Logged under the id "sms-test": open /api/trace/sms-test to see whether it went out.
    _pool.submit(_job, "sms-test", "LifeLine test: rescue-team SMS from the command post works.")
    return f"test SMS queued to {', '.join(mask(t) for t in TO)}"
