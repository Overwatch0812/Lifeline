"""
Reads backend/.env (KEY=value lines) into the environment before the other modules start.
A variable that is already set in the shell wins over the file, so tests and one-off runs can
override it. Copy .env.example to .env to start; the start script does that for you.
"""
from __future__ import annotations

import os
from pathlib import Path

ENV_FILE = Path(__file__).parent / ".env"


def load(path: Path = ENV_FILE) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)
