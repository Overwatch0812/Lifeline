"""
AI adapter: reads a field report and returns urgency / category / one-line summary.

Step 2 plugs in the distill model (Ollama, built by a teammate). Agree on this contract with them:

    POST $DISTILL_URL            body: {"id": "B313-165", "text": "...", "lat": 52.5, "lon": 13.4}
    200 ->  {"urgency": 0-3, "category": "medical|fire|flood|trapped|other", "summary": "..."}

The model service is model_service/serve.py (Gemma 4 E2B + our LoRA in llama-server). start.ps1
starts it with the backend and sets DISTILL_URL (or set DISTILL_URL yourself).
Without it a KEYWORD FALLBACK is used, and the dashboard labels it as such: it is not AI.
The service also returns "report" (people, injured, trapped, needs, hazard, place, note): stored in ai_raw.
The human always decides — the dashboard shows the original message next to this reading.
"""
from __future__ import annotations

import json
import os
import urllib.request

DISTILL_URL = os.environ.get("DISTILL_URL", "").strip()
TIMEOUT_S = float(os.environ.get("DISTILL_TIMEOUT_S", "90"))

# Fallback only. English + common Hindi/Hinglish words seen in tests.
_KEYWORDS = {
    3: ("man down", "unconscious", "not breathing", "bleeding", "trapped", "fire", "aag",
        "collapsed", "dying", "bachao", "help me", "sos"),
    2: ("injured", "hurt", "flood", "baadh", "gas", "smoke", "stuck", "fhase", "help", "madad"),
    1: ("need water", "need food", "pani", "khana", "medicine", "dawai", "shelter"),
}
_CATEGORY = {"fire": "fire", "aag": "fire", "smoke": "fire", "flood": "flood", "baadh": "flood",
             "trapped": "trapped", "stuck": "trapped", "fhase": "trapped", "bleeding": "medical",
             "injured": "medical", "man down": "medical", "unconscious": "medical", "gas": "gas"}


def status() -> str:
    return f"distill model at {DISTILL_URL}" if DISTILL_URL else "not connected (keyword fallback)"


def analyze(report_id: str, text: str, lat: float | None, lon: float | None) -> dict:
    """Always returns {urgency, category, summary, source, raw}. Never raises."""
    if DISTILL_URL:
        try:
            body = json.dumps({"id": report_id, "text": text, "lat": lat, "lon": lon}).encode()
            req = urllib.request.Request(DISTILL_URL, body, {"Content-Type": "application/json"})
            # CPU-only laptops: ~7 s per message, the first one after start up to ~25 s, plus queueing.
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                res = json.load(r)
            return {
                "urgency": max(0, min(3, int(res.get("urgency", 0)))),
                "category": str(res.get("category", "other"))[:40],
                "summary": str(res.get("summary", ""))[:300],
                "source": "ai",
                "raw": json.dumps(res)[:2000],
            }
        except Exception as e:  # model down / slow / bad JSON: fall back, but say so
            fb = _keywords(text)
            fb["summary"] = f"AI unavailable ({type(e).__name__}); keyword guess"
            return fb
    return _keywords(text)


def _keywords(text: str) -> dict:
    t = text.lower()
    urgency = next((lvl for lvl in (3, 2, 1) if any(k in t for k in _KEYWORDS[lvl])), 0)
    category = next((c for k, c in _CATEGORY.items() if k in t), "other")
    return {"urgency": urgency, "category": category, "summary": "", "source": "keywords", "raw": None}
