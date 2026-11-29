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


@pytest.fixture
def gw(client):
    """Talks to the backend like the gateway phone: with the right token."""
    class Gateway:
        headers = {"X-Gateway-Token": TOKEN}

        def send(self, line: str):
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
