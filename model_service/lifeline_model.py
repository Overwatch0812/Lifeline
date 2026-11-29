"""Our distil labs model (Gemma 4 E2B + LoRA) -> structured emergency report.

The model runs in llama.cpp's llama-server (OpenAI-compatible API) on this laptop, no internet:
    llama-server -m <gemma-4-E2B-it .gguf> --lora lifeline-lora.gguf --port 8081 --jinja -c 4096

Quick test:   python lifeline_model.py "hilfe wasser im keller 3 personen oma kann nicht laufen"
Settings (environment variables, all optional):
    LLAMA_URL           default http://127.0.0.1:8081/v1
    MODEL_TEMPERATURE   default 0   (always the most likely answer: stable triage)
    SAFETY_RULES        default true (clear life-threat words raise urgency to CRITICAL, never lower)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

LLAMA_URL = os.environ.get("LLAMA_URL", "http://127.0.0.1:8081/v1").rstrip("/")
TEMPERATURE = float(os.environ.get("MODEL_TEMPERATURE", "0"))
SAFETY_RULES = os.environ.get("SAFETY_RULES", "true").lower() == "true"

# The EXACT system prompt the model was trained with (copied from distil labs' model_client.py).
# The model must get it word for word, or it behaves worse.
TRAINED_SYSTEM = (Path(__file__).parent / "trained_system_prompt.txt").read_text(encoding="utf-8").strip()

URGENCIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW"]
NEEDS = ["medical", "rescue", "water", "food", "shelter", "evacuation", "other"]
HAZARDS = ["flood", "fire", "collapse", "storm", "chemical", "other"]

CRITICAL_WORDS = (
    "not breathing", "no breathing", "barely breathing", "unconscious", "unresponsive", "heart attack",
    "seizure", "heavy bleeding", "bleeding a lot", "bleeding badly", "under rubble", "under the rubble",
    "drowning", "in the water", "trapped in fire", "trapped by fire", "cant breathe", "can't breathe",
    "atmet nicht", "atmet kaum", "bewusstlos", "herzinfarkt", "krampfanfall", "blutet stark",
    "unter trümmern", "ertrinkt", "لا يتنفس", "فاقد الوعي", "تحت الركام", "نزيف", "يغرق", "غرق")


def parse_json_text(text: str):
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
    return None


def normalize(obj) -> dict:
    """Force any output into the exact report shape."""
    obj = obj if isinstance(obj, dict) else {}

    def to_int(v):
        if isinstance(v, bool) or v is None:
            return None
        try:
            n = int(v)
            return n if 0 <= n <= 10_000 else None
        except (TypeError, ValueError):
            return None

    def to_str(v, limit):
        if v is None or not str(v).strip() or str(v).strip().lower() == "null":
            return None
        return str(v).replace("|", "/").strip()[:limit]

    urgency = str(obj.get("urgency", "")).upper()
    hazard = obj.get("hazard")
    needs = obj.get("needs") or []
    if isinstance(needs, str):
        needs = [needs]
    return {
        "urgency": urgency if urgency in URGENCIES else "HIGH",
        "people": to_int(obj.get("people")),
        "injured": to_int(obj.get("injured")),
        "trapped": obj.get("trapped") if isinstance(obj.get("trapped"), bool) else None,
        "needs": sorted({str(n).lower() for n in needs if str(n).lower() in NEEDS}),
        "hazard": hazard.lower() if isinstance(hazard, str) and hazard.lower() in HAZARDS else None,
        "place": to_str(obj.get("place"), 24),
        "note": to_str(obj.get("note"), 60),
    }


def safety_floor(text: str, report: dict) -> dict:
    """Only raises, never lowers. The coordinator still decides."""
    t = text.lower()
    if report["urgency"] != "CRITICAL" and any(w in t for w in CRITICAL_WORDS):
        report = dict(report, urgency="CRITICAL", safety_rule=True)
    return report


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def model_endpoint(base: str) -> str:
    """The chat URL of the LOCAL llama-server. The model runs on this laptop, so only http(s) to
    this laptop is accepted: a changed setting can never make this send report text elsewhere (SSRF)."""
    u = urllib.parse.urlsplit(base.strip())
    if u.scheme not in ("http", "https") or u.hostname not in LOCAL_HOSTS or u.username or u.password:
        raise ValueError(f"LLAMA_URL must point at this laptop (http://127.0.0.1:<port>/v1), got {base!r}")
    port = f":{u.port}" if u.port else ""
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    return f"{u.scheme}://{host}{port}{u.path.rstrip('/')}/chat/completions"


def ask_model(text: str, url: str = None, lora_scale: float | None = None, timeout: float = 60):
    """Returns (parsed JSON or None, raw text). lora_scale=0 asks llama-server for the BASE model."""
    body = {"model": "lifeline",
            "messages": [{"role": "system", "content": TRAINED_SYSTEM}, {"role": "user", "content": text}],
            "temperature": TEMPERATURE, "top_p": 0.95, "top_k": 64,
            "response_format": {"type": "json_object"}, "max_tokens": 200,
            "chat_template_kwargs": {"enable_thinking": False}}
    if lora_scale is not None:
        body["lora"] = [{"id": 0, "scale": lora_scale}]
    req = urllib.request.Request(model_endpoint(url or LLAMA_URL),
                                 json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = json.load(r)["choices"][0]["message"].get("content") or ""
    return parse_json_text(raw), raw


def extract(text: str) -> tuple[dict, int]:
    """Never raises. On failure: HIGH + 'model failed, read the message' (nothing is lost)."""
    t0 = time.time()
    try:
        obj, _ = ask_model(text)
        report = normalize(obj) if obj is not None else None
    except Exception as e:
        print(f"[model] failed: {type(e).__name__}: {e}", file=sys.stderr)
        report = None
    if report is None:
        report = normalize({"urgency": "HIGH", "note": "model failed, read the message"})
    if SAFETY_RULES:
        report = safety_floor(text, report)
    return report, int((time.time() - t0) * 1000)


# ------------------------------------------------- shape for the LifeLine dashboard (backend/ai.py)
LEVEL = {"CRITICAL": 3, "HIGH": 2, "MEDIUM": 1, "LOW": 0}


def to_dashboard(report: dict) -> dict:
    """{urgency 0-3, category medical|fire|flood|trapped|gas|other, summary} as backend/ai.py expects."""
    hz = report["hazard"]
    if hz in ("fire", "flood"):
        category = hz
    elif hz == "chemical":
        category = "gas"
    elif report["trapped"]:
        category = "trapped"
    elif "medical" in report["needs"]:
        category = "medical"
    else:
        category = "other"
    bits = []
    if report["people"] is not None:
        bits.append(f"{report['people']} {'person' if report['people'] == 1 else 'people'}")
    if report["injured"]:
        bits.append(f"{report['injured']} injured")
    if report["trapped"]:
        bits.append("trapped")
    if report["needs"]:
        bits.append("needs " + ", ".join(report["needs"]))
    if report["place"]:
        bits.append(f"at {report['place']}")
    summary = " · ".join(bits)
    if report["note"]:
        summary = f"{summary}. {report['note']}" if summary else report["note"]
    if report.get("safety_rule"):
        summary += " (raised to CRITICAL by safety rule)"
    return {"urgency": LEVEL[report["urgency"]], "category": category, "summary": summary[:300]}


if __name__ == "__main__":
    msg = " ".join(sys.argv[1:]) or "pls help 4 of us on the roof, dad bleeding, water rising"
    rep, ms = extract(msg)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    print(json.dumps(to_dashboard(rep), ensure_ascii=False))
    print(f"{ms} ms")
