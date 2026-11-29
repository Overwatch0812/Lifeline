"""
Phone identity: every phone signs what it sends, with its OWN key.

Warnings from this laptop were already signed (signing.py). Reports (M), "I heard it" (A) and
heartbeats (H) come from phones, so without this anyone near the mesh could pretend to be phone B313
and send a fake report. Now each phone has its own Ed25519 key pair (made on the phone, the private
part never leaves it) and appends two fields to every message it starts:

    ...|<public key, base64>|<signature, base64url>

The signature covers the whole line EXCEPT hops (relays change hops) and the signature itself, so
it survives relaying and breaks on any other change. The laptop then checks:
  1. the signature is valid for the public key in the line (nothing was changed on the way);
  2. the phone id in the message id (and the deviceId field of A and H) is a real phone id;
  3. the key is the one this phone id first used (trust on first use, kept in the database):
     another device claiming B313 with a different key is rejected and logged.

A phone that was reinstalled has a new key: the dashboard's "Forget key" lets it in again.
"""
from __future__ import annotations

import base64
import binascii
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

import db
import protocol

PHONE_ID = re.compile(r"^[0-9A-F]{4}$")
SIGNED_TYPES = {"M", "A", "H"}


class Rejected(ValueError):
    def __init__(self, reason: str, status: int = 400):
        super().__init__(reason)
        self.status = status


def signed_text(m: protocol.MeshLine) -> str:
    """What the phone signed: the line without hops and without the signature (public key included)."""
    return f"{m.type}|{m.id}|" + "|".join(m.fields[:-1])


def _b64(s: str, url: bool) -> bytes:
    try:
        pad = "=" * (-len(s) % 4)
        return (base64.urlsafe_b64decode if url else base64.b64decode)(s + pad if url else s)
    except (binascii.Error, ValueError):
        return b""


def verify(m: protocol.MeshLine) -> protocol.MeshLine:
    """Check a phone's message; return it WITHOUT the key and signature fields. Raises Rejected."""
    if len(m.fields) < 3:
        raise Rejected("unsigned message (update the app on that phone)")
    pub_b64, sig_b64 = m.fields[-2], m.fields[-1]
    pub, sig = _b64(pub_b64, url=False), _b64(sig_b64, url=True)
    if len(pub) != 32 or len(sig) != 64:
        raise Rejected("unsigned or malformed signature (update the app on that phone)")
    try:
        Ed25519PublicKey.from_public_bytes(pub).verify(sig, signed_text(m).encode("utf-8"))
    except (InvalidSignature, ValueError):
        raise Rejected("signature does not match: the message was changed or forged")

    origin = m.origin_phone
    if not PHONE_ID.match(origin):
        raise Rejected("not a phone id")
    body = protocol.MeshLine(m.type, m.id, m.hops, m.fields[:-2], m.raw)
    protocol._check_fields(body)
    claimed = {"A": body.fields[1], "H": body.fields[0]}.get(m.type, origin)
    if claimed != origin:
        raise Rejected("the phone id inside the message does not match its sender")

    known = known_key(origin)
    if known is None:
        db.x("INSERT OR IGNORE INTO phone_keys (phone, pubkey, first_seen) VALUES (?,?,?)",
             (origin, pub_b64, db.now()))
        known = known_key(origin)
    if known != pub_b64:
        raise Rejected(f"phone {origin} is registered with another key: possible impersonation", 409)
    return body


def known_key(phone: str) -> str | None:
    rows = db.q("SELECT pubkey FROM phone_keys WHERE phone=?", (phone,))
    return rows[0]["pubkey"] if rows else None


def forget(phone: str) -> bool:
    return db.x("DELETE FROM phone_keys WHERE phone=?", (phone,)) > 0
