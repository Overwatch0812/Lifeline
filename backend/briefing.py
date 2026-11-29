"""
Situation briefing for the coordinator: Gemma turns the live state into a short summary.

Gemma (llama-server) keeps running: start.ps1 starts it once, with the friend's LifeLine adapter,
for reading reports (model_service/serve.py) AND for this briefing. The LifeLine adapter is switched OFF for this request
("lora" scale 0): it is trained to turn ONE message into JSON, the wrong skill here; plain Gemma
writes the summary.

Fast on a CPU laptop:
  - the text is STREAMED, so the first words show after a few seconds instead of ~25 s at the end;
  - the prompt holds only what matters (open reports, newest/most urgent first, capped);
  - the output is capped (about 120 words);
  - nothing changed since the last briefing -> the cached text comes back instantly.

Safety: Gemma only rewrites the facts given, every point names its report id, and the dashboard
labels the text as written by Gemma. Model off or failing -> the plain template, labelled as such.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.request
from typing import Iterator

LLAMA_URL = os.environ.get("LLAMA_URL", "http://127.0.0.1:8081/v1").rstrip("/")
MAX_REPORTS = 12          # most urgent first; more makes the prompt slower to read
MAX_TOKENS = 220
TIMEOUT_S = 120

LEVEL = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
# Plain words instead of status codes: a small model copies facts far more reliably than it applies rules.
STATUS = {"new": "NOT YET HANDLED", "acknowledged": "seen, nobody sent yet", "dispatched": "help dispatched"}

SYSTEM = (
    "You write the situation briefing for a disaster-response command post. Use ONLY the facts given. "
    "Never invent people, numbers, places, names or actions. Plain text, no markdown, no asterisks. "
    "Sections in this order, skipping empty ones: CRITICAL, HIGH, NEEDS, WARNINGS, MESH. Each heading "
    "on its own line followed by a colon, then one short line per point.\n"
    "CRITICAL and HIGH: what happened, then its handling state copied from the facts (e.g. "
    "'NOT YET HANDLED' or 'help dispatched'), then the report id in brackets, e.g. [B313-631]. "
    "Merge reports about the same incident.\n"
    "NEEDS: MEDIUM reports, with the report id in brackets.\n"
    "WARNINGS: each warning with how many phones heard it, e.g. 'CP-9 gas: heard by 2 of 2 phones'.\n"
    "MESH: one line with active phones and the gateway state.\n"
    "Brackets are ONLY for report ids. At most 120 words. No greeting, no closing sentence."
)

_cache: dict[str, str] = {}   # facts hash -> finished Gemma text


# ------------------------------------------------------------------------------------- facts

def facts(s: dict) -> str:
    """The live state as compact lines: everything Gemma may use, nothing else."""
    now = s["now"]
    open_inc = [i for i in s["incidents"] if i["status"] != "resolved"]
    open_inc.sort(key=lambda i: (-i["urgency"], -i["received_at"]))
    lines = [f"Open reports: {len(open_inc)} ({sum(1 for i in open_inc if i['urgency'] >= 3)} critical)."]
    for i in open_inc[:MAX_REPORTS]:
        mins = max(0, (now - i["received_at"]) // 60)
        reading = f" | reading: {i['ai_summary']}" if i.get("ai_summary") else ""
        lines.append(f"[{i['id']}] {LEVEL[i['urgency']]}, {STATUS.get(i['status'], i['status'])}, "
                     f"{mins} min ago | message: \"{i['text'][:160]}\"{reading}")
    if len(open_inc) > MAX_REPORTS:
        lines.append(f"(+{len(open_inc) - MAX_REPORTS} less urgent open reports not listed)")
    for w in s["warnings"][:3]:
        lines.append(f"Warning {w['id']} {w['hazard']} ({w['severity']}): \"{w['action']}\", "
                     f"heard by {w['confirmed']} of {s['phones_active']} active phones.")
    lines.append(f"Mesh: {s['phones_active']} phone(s) active in the last 3 minutes; gateway "
                 f"{'online' if s['gateway']['online'] else 'OFFLINE'}.")
    return "\n".join(lines)


def template(s: dict) -> str:
    """No model: the plain count-based draft (always correct, never pretty)."""
    open_inc = [i for i in s["incidents"] if i["status"] != "resolved"]
    urgent = [i for i in open_inc if i["urgency"] >= 3]
    lines = [
        f"{len(open_inc)} open incident(s), {len(urgent)} critical.",
        f"{s['phones_active']} phone(s) active in the last 3 minutes; gateway "
        f"{'online' if s['gateway']['online'] else 'OFFLINE'}.",
    ]
    for i in urgent[:5]:
        lines.append(f"- {i['phone']}: \"{i['text'][:80]}\" ({i['status']}) [{i['id']}]")
    if s["warnings"]:
        w = s["warnings"][0]
        lines.append(f"Last warning {w['id']} ({w['hazard']}): confirmed by {w['confirmed']} phone(s).")
    return "\n".join(lines)


def key(fact_text: str) -> str:
    # minutes-ago values change every minute; leave them out so an unchanged picture stays cached
    # SYSTEM is part of the key: new instructions never get an answer written under the old ones
    import re
    return hashlib.sha256((SYSTEM + re.sub(r"\d+ min ago", "", fact_text)).encode()).hexdigest()


def cached(fact_text: str) -> str | None:
    return _cache.get(key(fact_text))


# ------------------------------------------------------------------------------------- Gemma

def stream(fact_text: str) -> Iterator[str]:
    """Yield the briefing text piece by piece as Gemma writes it. Raises if the model is not there.

    The first network call happens before the first yield, so a dead model raises straight away
    (the caller can still fall back to the template)."""
    body = {
        "model": "lifeline",
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": "Facts:\n" + fact_text + "\n\nWrite the briefing."}],
        "temperature": 0.2, "top_p": 0.9, "max_tokens": MAX_TOKENS, "stream": True,
        "lora": [{"id": 0, "scale": 0.0}],                       # plain Gemma, adapter off
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(f"{LLAMA_URL}/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    resp = urllib.request.urlopen(req, timeout=TIMEOUT_S)
    return _pieces(resp, fact_text)


def _pieces(resp, fact_text: str) -> Iterator[str]:
    parts: list[str] = []
    with resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                delta = json.loads(data)["choices"][0].get("delta", {}).get("content") or ""
            except (ValueError, KeyError, IndexError):
                continue
            if delta:
                parts.append(delta)
                yield delta
    text = "".join(parts).strip()
    if text:
        _cache[key(fact_text)] = text
        while len(_cache) > 32:                 # bounded: only recent pictures are worth keeping
            _cache.pop(next(iter(_cache)))


def write(fact_text: str) -> tuple[str, float]:
    """Whole briefing at once (for the plain JSON endpoint). Returns (text, seconds)."""
    t0 = time.time()
    hit = cached(fact_text)
    if hit:
        return hit, 0.0
    return "".join(stream(fact_text)).strip(), time.time() - t0
