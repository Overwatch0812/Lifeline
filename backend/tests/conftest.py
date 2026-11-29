"""
Test setup. Runs BEFORE the backend modules are imported, so they pick up these settings:
a throwaway data folder (the real backend/data is never touched), a known gateway token and
no AI model (keyword fallback), whatever backend/.env says.
"""
import base64
import hashlib
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

import pytest

TOKEN = secrets.token_urlsafe(16)          # made fresh for every test run, never stored
os.environ["LIFELINE_DATA_DIR"] = tempfile.mkdtemp(prefix="lifeline-test-")
os.environ["LIFELINE_GATEWAY_TOKEN"] = TOKEN
os.environ["DISTILL_URL"] = ""
os.environ["LIFELINE_LOCAL_CLIENTS"] = "127.0.0.1,::1,testclient"   # TestClient's own address = this laptop
for _k in ("VONAGE_API_KEY", "VONAGE_API_SECRET", "RESCUE_SMS_TO"):
    os.environ[_k] = ""                     # never a real SMS from a test, whatever backend/.env says
os.environ["LLAMA_URL"] = "http://127.0.0.1:9/v1"   # no Gemma in tests, even if one runs on this laptop
os.environ["LIFELINE_KEY_DIR"] = tempfile.mkdtemp(prefix="lifeline-test-keys-")   # never the real key
# Test-only signing key, DERIVED from a public label at run time (no key material in the repo).
# The app test (WarningAuthTest.kt) derives the same one the same way.
TEST_SEED_LABEL = b"lifeline-test-signing-key"
TEST_SIGNING_KEY = base64.b64encode(hashlib.sha256(TEST_SEED_LABEL).digest()).decode()
os.environ["LIFELINE_SIGNING_KEY"] = TEST_SIGNING_KEY
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import db  # noqa: E402
import server  # noqa: E402


@pytest.fixture(autouse=True)
def empty_db():
    """Every test starts with no reports, warnings, phones or counters."""
    db.clear_live_data(include_phones=True)
    db.x("DELETE FROM meta")
    yield


@pytest.fixture
def client():
    return TestClient(server.app)


def phone_key(phone: str):
    """Each test phone's own signing key, derived at run time (like a real phone's, but repeatable)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(f"test-phone-{phone}".encode()).digest())


def sign_line(line: str, key=None) -> str:
    """Sign an M/A/H line the way the app does: ...|<public key>|<signature over the line minus hops>."""
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    parts = line.split("|")
    key = key or phone_key(parts[1].split("-")[0])
    pub = base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
    signed = "|".join(parts[:2] + parts[3:] + [pub])
    sig = base64.urlsafe_b64encode(key.sign(signed.encode())).decode().rstrip("=")
    return f"{line}|{pub}|{sig}"


@pytest.fixture
def gw(client):
    """Talks to the backend like the gateway phone: with the right token, phone messages signed."""
    class Gateway:
        headers = {"X-Gateway-Token": TOKEN}

        def send(self, line: str, sign: bool = True):
            if sign and line[:2] in ("M|", "A|", "H|"):
                line = sign_line(line)
            return client.post("/gateway/ingest", json={"message": line}, headers=self.headers)

        def outbox(self):
            return client.get("/gateway/outbox", headers=self.headers)
    return Gateway()


def wait_for(check, timeout=3.0):
    """The AI rating runs in a background thread: wait for it instead of sleeping a fixed time."""
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False
