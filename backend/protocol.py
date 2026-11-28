"""
Mesh message format — must match app/src/main/java/org/lifeline/app/Protocol.kt.

  M|id|hops|time|lat,lon|text                                      report
  W|id|hops|issued|expires|speakAt|lat,lon,radius|hazard|action|severity|signature
  A|id|hops|warningId|deviceId|time                                "I heard it"
  H|id|hops|deviceId|time|battery|peers                            heartbeat

Times are epoch SECONDS. Ids are "<phoneId>-<counter>" (phones) or "CP-<n>" (this laptop).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

START_HOPS = 5
TYPES = {"M", "W", "A", "H"}


@dataclass
class MeshLine:
    type: str
    id: str
    hops: int
    fields: list[str]           # everything after hops
    raw: str

    @property
    def origin_phone(self) -> str:
        return self.id.split("-")[0]


class BadLine(ValueError):
    pass


def parse(raw: str) -> MeshLine:
    line = raw.strip()
    if not line or len(line) > 2000:
        raise BadLine("empty or too long")
    parts = line.split("|")
    if len(parts) < 4 or parts[0] not in TYPES:
        raise BadLine("unknown type")
    try:
        hops = int(parts[2])
    except ValueError:
        raise BadLine("hops is not a number")
    if not parts[1] or len(parts[1]) > 40 or not 0 <= hops <= 10:
        raise BadLine("bad id or hops")
    msg = MeshLine(parts[0], parts[1], hops, parts[3:], line)
    _check_fields(msg)
    return msg


def _check_fields(m: MeshLine) -> None:
    need = {"M": 3, "A": 3, "H": 4, "W": 8}[m.type]
    if len(m.fields) < need:
        raise BadLine(f"{m.type} needs {need} fields after hops")


@dataclass
class Report:
    id: str
    phone: str
    hops_left: int
    sent_at: int
    lat: float | None
    lon: float | None
    text: str


def as_report(m: MeshLine) -> Report:
    t, latlon = m.fields[0], m.fields[1]
    text = "|".join(m.fields[2:])        # phones replace '|' in text, but be tolerant
    lat = lon = None
    try:
        a, b = latlon.split(",")
        lat, lon = float(a), float(b)
    except ValueError:
        pass
    return Report(m.id, m.origin_phone, m.hops, int(t) if t.isdigit() else int(time.time()), lat, lon, text)


def clean(text: str, limit: int = 200) -> str:
    """'|' separates fields, so it can never appear inside one."""
    return " ".join(str(text).replace("|", "/").split())[:limit]


@dataclass
class Warning:
    id: str
    hazard: str
    action: str
    severity: str
    lat: float
    lon: float
    radius_m: int
    issued_at: int = field(default_factory=lambda: int(time.time()))
    ttl_s: int = 3600
    signature: str = "UNSIGNED"   # step 4: Ed25519 signature (see signing TODO in server.py)

    def signed_part(self) -> str:
        """Everything the signature will cover. hops is excluded so relays keep it valid."""
        return (f"W|{self.id}|{self.issued_at}|{self.issued_at + self.ttl_s}|{self.issued_at}|"
                f"{self.lat:.5f},{self.lon:.5f},{self.radius_m}|"
                f"{clean(self.hazard, 40)}|{clean(self.action)}|{clean(self.severity, 20)}")

    def line(self) -> str:
        return (f"W|{self.id}|{START_HOPS}|{self.issued_at}|{self.issued_at + self.ttl_s}|{self.issued_at}|"
                f"{self.lat:.5f},{self.lon:.5f},{self.radius_m}|"
                f"{clean(self.hazard, 40)}|{clean(self.action)}|{clean(self.severity, 20)}|{self.signature}")
