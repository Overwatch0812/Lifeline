"""Turn messy emergency messages into clear incident reports, with our model (no internet).

The model must be running (llama-server on port 8081). Then:
    python3 model_service/report.py "hilfe wasser im keller 3 personen oma kann nicht laufen"
    python3 model_service/report.py                 -> type messages one by one, Enter = report, empty line = quit
    python3 model_service/report.py --file msgs.txt -> one message per line, all reports into reports.txt
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import lifeline_model as lm

ICON = {"CRITICAL": "🔴", "HIGH": "🟠", "MEDIUM": "🟡", "LOW": "🟢"}


def show(v, empty="not stated"):
    if v is None or v == []:
        return empty
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, list):
        return ", ".join(v)
    return str(v)


def report_text(message: str) -> str:
    r, ms = lm.extract(message)
    lines = [
        "=" * 60,
        f"{ICON[r['urgency']]}  INCIDENT REPORT — {r['urgency']}" + ("  (raised by safety rule)" if r.get("safety_rule") else ""),
        "=" * 60,
        f"Message:   \"{message}\"",
        "-" * 60,
        f"Urgency:   {r['urgency']}",
        f"People:    {show(r['people'])}",
        f"Injured:   {show(r['injured'])}",
        f"Trapped:   {show(r['trapped'], 'unknown')}",
        f"Needs:     {show(r['needs'], 'none stated')}",
        f"Hazard:    {show(r['hazard'], 'none')}",
        f"Place:     {show(r['place'])}",
        f"Key fact:  {show(r['note'], '-')}",
        "-" * 60,
        f"Summary:   {lm.to_dashboard(r)['summary'] or '-'}",
        f"Model time: {ms} ms · offline · Lifeline (distil labs fine-tune of Gemma 4 E2B)",
        "",
    ]
    return "\n".join(lines)


def main():
    args = sys.argv[1:]
    if args[:1] == ["--file"]:
        src = Path(args[1])
        out = src.with_name("reports.txt")
        msgs = [l.strip() for l in src.read_text(encoding="utf-8").splitlines() if l.strip()]
        texts = []
        for i, m in enumerate(msgs, 1):
            texts.append(report_text(m))
            print(f"\r{i}/{len(msgs)}", end="", flush=True)
        out.write_text("\n".join(texts), encoding="utf-8")
        print(f"\nWritten: {out}")
    elif args:
        print(report_text(" ".join(args)))
    else:
        print("Type an emergency message and press Enter (empty line = quit).")
        while True:
            try:
                m = input("> ").strip()
            except EOFError:
                break
            if not m:
                break
            print(report_text(m))


if __name__ == "__main__":
    main()
