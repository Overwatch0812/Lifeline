"""
SQLite = LIVE STATE: rows that change (incidents and their status, phones, warnings).
The append-only history of every event goes to ClickHouse later (step 3); see history.py.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path

DATA_DIR = Path(os.environ.get("LIFELINE_DATA_DIR") or Path(__file__).parent / "data")
DB_PATH = DATA_DIR / "lifeline.db"
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id           TEXT PRIMARY KEY,          -- report id from the mesh, e.g. B313-165
    phone        TEXT NOT NULL,
    text         TEXT NOT NULL,             -- original message, never changed
    lat          REAL,
    lon          REAL,
    sent_at      INTEGER NOT NULL,          -- phone clock, epoch s
    received_at  INTEGER NOT NULL,          -- laptop clock, epoch s
    hops_left    INTEGER NOT NULL,
    status       TEXT NOT NULL DEFAULT 'new',   -- new | acknowledged | dispatched | resolved
    urgency      INTEGER NOT NULL DEFAULT 0,    -- 0..3, from the AI (or the keyword fallback)
    urgency_src  TEXT NOT NULL DEFAULT 'none',  -- 'ai' | 'keywords' | 'none'
    ai_category  TEXT,
    ai_summary   TEXT,
    ai_raw       TEXT,
    updated_at   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS phones (
    phone      TEXT PRIMARY KEY,
    battery    INTEGER,
    peers      INTEGER,
    last_seen  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS warnings (
    id          TEXT PRIMARY KEY,           -- CP-<n>
    hazard      TEXT NOT NULL,
    action      TEXT NOT NULL,
    severity    TEXT NOT NULL,
    lat         REAL NOT NULL,
    lon         REAL NOT NULL,
    radius_m    INTEGER NOT NULL,
    line        TEXT NOT NULL,              -- exact W line sent into the mesh
    created_at  INTEGER NOT NULL,
    expires_at  INTEGER NOT NULL,
    picked_up_at INTEGER                    -- first time the gateway fetched it
);
CREATE TABLE IF NOT EXISTS acks (
    warning_id  TEXT NOT NULL,
    phone       TEXT NOT NULL,
    at          INTEGER NOT NULL,
    PRIMARY KEY (warning_id, phone)
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS phone_keys (           -- each phone's public key, first one wins
    phone      TEXT PRIMARY KEY,
    pubkey     TEXT NOT NULL,
    first_seen INTEGER NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


_con = connect()
_con.executescript(SCHEMA)
# Added later: each phone's live position from its heartbeat (older databases get the columns here).
for _col, _type in (("lat", "REAL"), ("lon", "REAL"), ("accuracy_m", "INTEGER"), ("located_at", "INTEGER")):
    if _col not in {r[1] for r in _con.execute("PRAGMA table_info(phones)")}:
        _con.execute(f"ALTER TABLE phones ADD COLUMN {_col} {_type}")
_con.commit()


def q(sql: str, args: tuple = ()) -> list[dict]:
    with _lock:
        return [dict(r) for r in _con.execute(sql, args).fetchall()]


def x(sql: str, args: tuple = ()) -> int:
    """Execute + commit; returns rows changed."""
    with _lock:
        cur = _con.execute(sql, args)
        _con.commit()
        return cur.rowcount


def now() -> int:
    return int(time.time())


CLEARABLE = ("acks", "warnings", "incidents")


def clear_live_data(include_phones: bool = False) -> None:
    """Empty reports, warnings and confirmations in one transaction.

    Phones are kept by default: they are the live picture of the mesh, not test data.
    Meta is always kept (the warning counter), so warning ids never repeat: phones would drop a
    reused id as already seen."""
    with _lock:
        with _con:
            for table in CLEARABLE + (("phones", "phone_keys") if include_phones else ()):
                _con.execute(f"DELETE FROM {table}")


def next_warning_id() -> str:
    with _lock:
        row = _con.execute("SELECT v FROM meta WHERE k='warn_counter'").fetchone()
        n = int(row["v"]) + 1 if row else 1
        _con.execute("INSERT OR REPLACE INTO meta VALUES ('warn_counter', ?)", (str(n),))
        _con.commit()
    return f"CP-{n}"
