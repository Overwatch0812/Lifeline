"""
Append-only event history.

Step 3 moves this to ClickHouse (fast statistics + the dashboard's Trace button). Until then every
event is appended to data/events.jsonl with the same fields, so nothing is lost and the import later
is a straight copy. Keep record() as the ONLY way events are written.

Events: report_received, heartbeat, ack_received, warning_created, warning_picked_up,
        incident_status, duplicate
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

MAX_BYTES = 50 * 1024 * 1024
EVENTS = Path(os.environ.get("LIFELINE_DATA_DIR") or Path(__file__).parent / "data") / "events.jsonl"
_lock = threading.Lock()


def record(event: str, **data) -> None:
    row = {"t_ms": int(time.time() * 1000), "event": event, **data}
    EVENTS.parent.mkdir(parents=True, exist_ok=True)
    if EVENTS.exists() and EVENTS.stat().st_size > MAX_BYTES:
        archive()                       # bounded: a flood of messages cannot fill the disk with one file
    with _lock, EVENTS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def archive() -> str | None:
    """Move the event log aside (events-<time>.jsonl) and start a fresh one. Returns the new name."""
    with _lock:
        if not EVENTS.exists() or EVENTS.stat().st_size == 0:
            return None
        target = EVENTS.with_name(f"events-{time.strftime('%Y%m%d-%H%M%S')}.jsonl")
        n = 1
        while target.exists():
            target = EVENTS.with_name(f"events-{time.strftime('%Y%m%d-%H%M%S')}-{n}.jsonl")
            n += 1
        EVENTS.rename(target)
        return target.name


def for_message(msg_id: str, limit: int = 200) -> list[dict]:
    """Every event about one message id (used by the Trace view until ClickHouse exists)."""
    if not EVENTS.exists():
        return []
    out = []
    with _lock, EVENTS.open(encoding="utf-8") as f:
        for line in f:
            if msg_id in line:
                row = json.loads(line)
                if msg_id in (row.get("id"), row.get("warning_id")):
                    out.append(row)
    return out[-limit:]
