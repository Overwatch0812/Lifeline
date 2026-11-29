"""
Mesh message format — must match app/src/main/java/org/lifeline/app/Protocol.kt.

  M|id|hops|time|lat,lon|text                                      report
  W|id|hops|issued|expires|speakAt|lat,lon,radius|hazard|action|severity|signature
  A|id|hops|warningId|deviceId|time                                "I heard it"
  H|id|hops|deviceId|time|battery|peers|lat,lon,accuracy          heartbeat (position: the phone's GPS)

A report or heartbeat with no GPS fix yet has an EMPTY lat,lon field. The position on H is optional
(older app versions send 4 fields), so the dashboard can show where every phone is right now.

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
    if len(parts) > 16:
        raise BadLine("too many fields")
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


def lat_lon(field: str) -> tuple[float, float, int | None] | None:
    """ "52.52000,13.40500[,12]" -> (lat, lon, accuracy_m); empty, malformed or impossible -> None."""
    try:
        parts = field.split(",")
        lat, lon = float(parts[0]), float(parts[1])
        acc = int(float(parts[2])) if len(parts) > 2 and parts[2] else None
    except (ValueError, IndexError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or lat != lat or lon != lon:
        return None
    return lat, lon, acc


def as_report(m: MeshLine) -> Report:
    t, latlon = m.fields[0], m.fields[1]
    text = "|".join(m.fields[2:])[:500]  # phones replace '|' in text and cap it at 300
    pos = lat_lon(latlon)
    lat, lon = (pos[0], pos[1]) if pos else (None, None)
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
