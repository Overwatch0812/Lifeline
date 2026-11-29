"""Evaluation: untuned Gemma 4 E2B vs our distil labs model vs our model + safety rules vs Gemini.

Test set: a CSV with the SAME columns as the training sheet, written by hand (never by Gemini, never
copied from training data):
    message,urgency,people,injured,trapped,needs,hazard,place,note

Run (llama-server must be running with --lora):
    python model_service/eval.py model_service/test.csv
    python model_service/eval.py model_service/test.csv --models base,lifeline,lifeline+rules,gemini
Gemini needs GEMINI_API_KEY and GEMINI_MODEL (exact name from AI Studio "Get code") as environment variables.

"base" = the same Gemma 4 E2B in the same llama-server with our adapter switched OFF for that request
(lora scale 0), so the only difference is our fine-tuning. Same system prompt for every model.
Writes model_service/eval_results.md and model_service/eval_outputs.jsonl
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import os
import re
import statistics
import sys
import time
import urllib.request
from pathlib import Path

import lifeline_model as lm

HERE = Path(__file__).parent
LEVELS = lm.URGENCIES


def load_csv(path):
    rows, bad = [], []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for i, r in enumerate(csv.DictReader(f), start=2):
            r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
            if not r.get("message"):
                continue
            g = lm.normalize({
                "urgency": r.get("urgency"), "people": r.get("people") or None, "injured": r.get("injured") or None,
                "trapped": {"yes": True, "true": True, "no": False, "false": False}.get(r.get("trapped", "").lower()),
                "needs": [n.strip() for n in r.get("needs", "").split(",") if n.strip()],
                "hazard": r.get("hazard") or None, "place": r.get("place") or None, "note": r.get("note") or None})
            if r.get("urgency", "").upper() not in LEVELS:
                bad.append(f"row {i}: urgency '{r.get('urgency')}'")
                continue
            rows.append({"message": r["message"], "gold": g})
    if bad:
        print("Skipped rows:\n  " + "\n  ".join(bad))
    return rows


def gemini(message):
    key, model = os.environ.get("GEMINI_API_KEY", ""), os.environ.get("GEMINI_MODEL", "")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", model):   # it goes into the URL path: model names only
        raise SystemExit(f"GEMINI_MODEL must be a model name like gemini-2.5-flash, got {model!r}")
    body = {"systemInstruction": {"parts": [{"text": lm.TRAINED_SYSTEM}]},
            "contents": [{"role": "user", "parts": [{"text": message}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        json.dumps(body).encode(), {"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    raw = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
    return lm.parse_json_text(raw), raw


def run(name, message, base_url):
    t0 = time.time()
    try:
        if name == "gemini":
            obj, raw = gemini(message)
        elif name == "base":
            obj, raw = lm.ask_model(message, url=base_url, lora_scale=None if base_url else 0.0, timeout=120)
        else:
            obj, raw = lm.ask_model(message, timeout=120)
    except Exception as e:
        obj, raw = None, f"ERROR {type(e).__name__}: {e}"
    valid = isinstance(obj, dict) and str(obj.get("urgency", "")).upper() in LEVELS
    pred = lm.normalize(obj) if valid else None
    if pred and name == "lifeline+rules":
        pred = lm.safety_floor(message, pred)
    return pred, raw, time.time() - t0


def f1(p, g):
    p, g = set(p), set(g)
    if not p and not g:
        return 1.0
    tp = len(p & g)
    return 0.0 if tp == 0 else 2 * tp / (len(p) + len(g))


def score(rows, preds):
    n = len(rows)
    valid = sum(p is not None for p in preds)
    urg = sum(p is not None and p["urgency"] == r["gold"]["urgency"] for r, p in zip(rows, preds))
    crit = [(r, p) for r, p in zip(rows, preds) if r["gold"]["urgency"] == "CRITICAL"]
    crit_ok = sum(p is not None and p["urgency"] == "CRITICAL" for r, p in crit)
    counts = sum(p is not None and p["people"] == r["gold"]["people"] and p["injured"] == r["gold"]["injured"]
                 for r, p in zip(rows, preds))
    needs = statistics.mean(f1(p["needs"], r["gold"]["needs"]) if p else 0.0 for r, p in zip(rows, preds))
    # hallucination: a number the message did not state (gold empty, model gave one)
    halluc = sum(p is not None and ((r["gold"]["people"] is None and p["people"] is not None) or
                                    (r["gold"]["injured"] is None and p["injured"] is not None))
                 for r, p in zip(rows, preds))
    hz = sum(p is not None and p["hazard"] == r["gold"]["hazard"] for r, p in zip(rows, preds))
    under = sum(p is not None and LEVELS.index(p["urgency"]) > LEVELS.index(r["gold"]["urgency"])
                for r, p in zip(rows, preds))
    pct = lambda x: f"{100 * x / n:.0f}%"
    return {"Valid JSON": pct(valid), "Urgency acc.": pct(urg),
            "CRITICAL recall": f"{crit_ok}/{len(crit)}" if crit else "–",
            "Under-triage": pct(under), "Counts acc.": pct(counts), "Hazard acc.": pct(hz),
            "Needs F1": f"{needs:.2f}", "Invented numbers": pct(halluc)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("test_csv")
    ap.add_argument("--models", default="base,lifeline,lifeline+rules,gemini")
    ap.add_argument("--base-url", default=None, help="separate llama-server WITHOUT --lora for the base model")
    a = ap.parse_args()
    rows = load_csv(a.test_csv)
    if not rows:
        sys.exit("No test rows found.")
    names = [m.strip() for m in a.models.split(",") if m.strip()]
    if "gemini" in names and not (os.environ.get("GEMINI_API_KEY") and os.environ.get("GEMINI_MODEL")):
        print("Skipping gemini: set GEMINI_API_KEY and GEMINI_MODEL")
        names.remove("gemini")
    results, outputs, lat = {}, [], {}
    workers = int(os.environ.get("EVAL_WORKERS", "4"))   # llama-server answers 4 requests at once
    for name in names:
        t0 = time.time()
        if name == "lifeline+rules" and "lifeline" in results:
            # no new model calls: same answers as "lifeline", plus the safety rule
            preds = [lm.safety_floor(r["message"], p) if p else None for r, p in zip(rows, results["lifeline"])]
            times = [s for o in outputs if o["model"] == "lifeline" for s in [o["seconds"]]]
            raws = [o["raw"] for o in outputs if o["model"] == "lifeline"]
        else:
            done = [0]
            def one(r, _name=name):
                res = run(_name, r["message"], a.base_url)
                done[0] += 1
                print(f"\r{_name:<15} {done[0]}/{len(rows)}", end="", flush=True)
                return res
            with ThreadPoolExecutor(max_workers=1 if name == "gemini" else workers) as ex:
                res = list(ex.map(one, rows))
            preds, raws, times = [x[0] for x in res], [x[1] for x in res], [x[2] for x in res]
            print(f"   ({time.time() - t0:.0f} s)")
        for r, p, raw, sec in zip(rows, preds, raws, times):
            outputs.append({"model": name, "message": r["message"], "gold": r["gold"], "pred": p,
                            "raw": raw[:1000], "seconds": round(sec, 2)})
        results[name] = preds
        lat[name] = statistics.median(times)
    if "base" in results and "lifeline" in results and results["base"] == results["lifeline"]:
        print("WARNING: base and lifeline answered identically. llama-server probably ignored 'lora scale 0'."
              " Start a second llama-server WITHOUT --lora on port 8082 and add --base-url http://127.0.0.1:8082/v1")

    head = ["Model"] + list(score(rows, results[names[0]]).keys()) + ["Median latency"]
    lines = ["# Lifeline evaluation", "",
             f"{len(rows)} hand-written test messages the model never saw. Same system prompt for every model. "
             "base = Gemma 4 E2B without our fine-tuning; lifeline = our distil labs fine-tune; "
             "lifeline+rules = plus the backend safety rule (only raises urgency); gemini = big cloud model.", "",
             "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for name in names:
        s = score(rows, results[name])
        lines.append(f"| {name} | " + " | ".join(s.values()) + f" | {lat[name]:.1f} s |")
    best = "lifeline+rules" if "lifeline+rules" in results else names[-1]
    lines += ["", f"## Urgency confusion matrix ({best}; rows = truth, columns = predicted)", "",
              "| truth \\ predicted | " + " | ".join(LEVELS) + " | failed |", "|---|" + "---|" * 5]
    for g in LEVELS:
        cells = [sum(1 for r, p in zip(rows, results[best]) if r["gold"]["urgency"] == g and p and p["urgency"] == x)
                 for x in LEVELS]
        failed = sum(1 for r, p in zip(rows, results[best]) if r["gold"]["urgency"] == g and p is None)
        lines.append(f"| {g} | " + " | ".join(map(str, cells)) + f" | {failed} |")
    if "base" in results and "lifeline" in results:
        lines += ["", "## Examples: base wrong, ours right (urgency)", ""]
        k = 0
        for r, b, l in zip(rows, results["base"], results["lifeline"]):
            gu = r["gold"]["urgency"]
            if l and l["urgency"] == gu and (b is None or b["urgency"] != gu) and k < 3:
                lines.append(f"- \"{r['message']}\": truth {gu}, base {b['urgency'] if b else 'invalid'}, ours {l['urgency']}")
                k += 1
    (HERE / "eval_results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with open(HERE / "eval_outputs.jsonl", "w", encoding="utf-8") as f:
        for o in outputs:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    print("\n".join(lines[4:4 + len(names) + 2]))
    print("\nWritten: model_service/eval_results.md and model_service/eval_outputs.jsonl")


if __name__ == "__main__":
    main()
