"""
Ed25519 signing of warnings (roadmap step 4).

The laptop holds the PRIVATE key and signs every warning it sends into the mesh. Every phone has
the PUBLIC key built into the app and drops any warning whose signature does not check out, so a
phone in the mesh cannot fake a warning, and nobody can change one on the way.

  backend/.env  LIFELINE_SIGNING_KEY=...   SECRET private key (base64). .env is never committed.
  backend/keys/warning_public.key          public key (base64); the app build reads this file

The private key is created on the first start and written into .env. Losing it means a new key
pair, and then every phone needs the app rebuilt with the new public key, so back .env up.

What is signed: protocol.Warning.signed_part(), the whole W line WITHOUT hops (relays change hops)
and without the signature itself. Signature = base64url, no padding (86 characters).
"""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

import env

ENV_VAR = "LIFELINE_SIGNING_KEY"
ENV_FILE: Path = env.ENV_FILE
KEY_DIR = Path(os.environ.get("LIFELINE_KEY_DIR") or Path(__file__).parent / "keys")
PUBLIC = KEY_DIR / "warning_public.key"
LEGACY_PRIVATE = KEY_DIR / "warning_private.pem"   # where the key lived before it moved into .env

_key: Ed25519PrivateKey | None = None


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _private_b64(key: Ed25519PrivateKey) -> str:
    raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                            serialization.NoEncryption())
    return base64.b64encode(raw).decode("ascii")


def _store_in_env(key: Ed25519PrivateKey) -> None:
    """Write the key into .env: replace an empty/old LIFELINE_SIGNING_KEY line or add one."""
    line = f"{ENV_VAR}={_private_b64(key)}"
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    for i, existing in enumerate(lines):
        if existing.strip().startswith(f"{ENV_VAR}="):
            lines[i] = line
            break
    else:
        lines += ["", "# Warning signing private key (Ed25519). SECRET: anyone with it can send warnings.", line]
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[ENV_VAR] = _private_b64(key)


def _load_or_create() -> Ed25519PrivateKey:
    global _key
    if _key is not None:
        return _key
    value = os.environ.get(ENV_VAR, "").strip()
    if value:
        key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(value))
    elif LEGACY_PRIVATE.exists():
        # Older setup kept the key in its own file: move it into .env, same key (phones keep working).
        key = serialization.load_pem_private_key(LEGACY_PRIVATE.read_bytes(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise RuntimeError(f"{LEGACY_PRIVATE} is not an Ed25519 key")
        _store_in_env(key)
        LEGACY_PRIVATE.unlink()
    else:
        key = Ed25519PrivateKey.generate()
        _store_in_env(key)
    # Always (re)write the public half, so the app build can never pick up a stale one.
    KEY_DIR.mkdir(parents=True, exist_ok=True)
    PUBLIC.write_text(public_key_b64(key) + "\n", encoding="ascii")
    _key = key
    return key


def public_key_b64(key: Ed25519PrivateKey | None = None) -> str:
    """Raw 32-byte public key, standard base64. This is what the app build embeds."""
    key = key or _load_or_create()
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


def fingerprint() -> str:
    """Short id of the public key, shown by the server and the app so you can see they match."""
    return hashlib.sha256(base64.b64decode(public_key_b64())).hexdigest()[:8]


def sign(text: str) -> str:
    return _b64url(_load_or_create().sign(text.encode("utf-8")))


def verify(text: str, signature: str, public_b64: str | None = None) -> bool:
    """Same check the phones do. Used by the tests."""
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64 or public_key_b64()))
        pub.verify(base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)), text.encode("utf-8"))
        return True
    except Exception:
        return False


if __name__ == "__main__":
    # python backend/signing.py  -> create the key if missing and print the public key
    env.load()
    print(f"public key  {public_key_b64()}")
    print(f"fingerprint {fingerprint()}")
    print(f"private key {ENV_FILE} ({ENV_VAR}, secret)\npublic file {PUBLIC}")
