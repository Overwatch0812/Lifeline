"""Security hardening (Aikido AI review): phone signatures, access control, limits, gateway TLS."""
import hashlib
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import server
import tls
from conftest import TOKEN, sign_line, wait_for

NOW = int(time.time())


def report(n=1, phone="B313", text="fire on floor 2"):
    return f"M|{phone}-{n}|5|{NOW}|52.5,13.4|{text}"


def incidents(client):
    return client.get("/api/state").json()["incidents"]


# ---------------------------------------------------------------- authenticity of phone messages

def test_signed_report_is_accepted_and_the_key_is_pinned(client, gw):
    assert gw.send(report()).status_code == 200
    assert [i["id"] for i in incidents(client)] == ["B313-1"]
    assert next(p for p in client.get("/api/state").json()["phones"] if p["phone"] == "B313")["verified"]


def test_unsigned_report_is_refused(client, gw):
    r = gw.send(report(), sign=False)
    assert r.status_code == 400 and "unsigned" in r.json()["detail"]
    assert incidents(client) == []


def test_changed_text_breaks_the_signature(client, gw):
    signed = sign_line(report(text="all fine here"))
    forged = signed.replace("all fine here", "fire everywhere")
    r = client.post("/gateway/ingest", json={"message": forged}, headers=gw.headers)
    assert r.status_code == 400 and "signature" in r.json()["detail"]


def test_relayed_copy_with_fewer_hops_still_verifies(client, gw):
    signed = sign_line(report())
    relayed = signed.replace("|5|", "|2|", 1)
    assert client.post("/gateway/ingest", json={"message": relayed}, headers=gw.headers).status_code == 200


def test_another_device_claiming_the_same_phone_id_is_refused(client, gw):
    gw.send(report(1))                                            # the real B313 is seen first
    impostor = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"impostor").digest())
    r = client.post("/gateway/ingest", json={"message": sign_line(report(2, text="fake"), key=impostor)},
                    headers=gw.headers)
    assert r.status_code == 409 and "another key" in r.json()["detail"]
    assert [i["id"] for i in incidents(client)] == ["B313-1"]


def test_forget_key_lets_a_reinstalled_phone_back_in(client, gw):
    gw.send(report(1))
    new_key = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"reinstalled").digest())
    line = sign_line(report(2), key=new_key)
    assert client.post("/gateway/ingest", json={"message": line}, headers=gw.headers).status_code == 409
    assert client.post("/api/phones/B313/forget-key").json()["forgotten"] is True
    assert client.post("/gateway/ingest", json={"message": line}, headers=gw.headers).status_code == 200


def test_ack_or_heartbeat_for_another_phone_is_refused(client, gw):
    # signed by B313 but claims to be 17B9's confirmation / heartbeat
    assert gw.send(f"A|B313-3|5|CP-1|17B9|{NOW}").status_code == 400
    assert gw.send(f"H|B313-4|5|17B9|{NOW}|80|1|").status_code == 400


def test_not_a_phone_id_is_refused(gw):
    assert gw.send(f"M|EVIL-PHONE-1|5|{NOW}|52.5,13.4|hi").status_code == 400


# ---------------------------------------------------------------- access control

def test_dns_rebinding_host_is_refused(client):
    assert client.get("/api/state", headers={"Host": "attacker.example:8000"}).status_code == 400
    assert client.get("/api/state", headers={"Host": "127.0.0.1:8000"}).status_code == 200
    assert client.get("/api/state", headers={"Host": "localhost:8000"}).status_code == 200


def test_cross_site_requests_cannot_change_anything(client):
    body = {"confirm": "CLEAR"}
    assert client.post("/api/clear-data", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/clear-data", json=body, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/clear-data", json=body, headers={"Origin": "http://testserver"}).status_code == 200


def test_gateway_needs_a_token_configured(client, monkeypatch):
    monkeypatch.setattr(server, "GATEWAY_TOKEN", "")
    assert client.get("/gateway/outbox", headers={"X-Gateway-Token": ""}).status_code == 503


# ---------------------------------------------------------------- limits

def test_oversized_request_is_refused(client, gw):
    r = client.post("/gateway/ingest", content="M|" + "x" * 20_000, headers=gw.headers)
    assert r.status_code == 413


def test_too_many_fields_is_refused(gw):
    assert gw.send("M|B313-1|5|" + "|".join(["x"] * 30), sign=False).status_code == 400


def test_gateway_flood_is_rate_limited(client, monkeypatch):
    monkeypatch.setattr(server, "_buckets", server.defaultdict(lambda: [3, time.monotonic()]))
    monkeypatch.setattr(server, "RATE_PER_S", 0.001)
    codes = [client.get("/gateway/outbox", headers={"X-Gateway-Token": TOKEN}).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429


def test_ai_queue_is_bounded(client, gw, monkeypatch):
    monkeypatch.setattr(server, "_ai_waiting", server.AI_QUEUE_MAX)      # model is busy with a backlog
    gw.send(report(9, text="man down, not breathing"))
    i = incidents(client)[0]
    assert i["urgency"] == 3 and i["ai_summary"].startswith("AI busy")


# ---------------------------------------------------------------- gateway TLS certificate

def test_gateway_certificate_is_made_once_and_pinned_by_fingerprint():
    cert, key = tls.ensure()
    fp = tls.fingerprint()
    assert cert.exists() and key.exists() and len(fp) == 64
    assert "lifeline-test-keys-" in str(cert)                     # never the real key folder
    assert tls.ensure() == (cert, key) and tls.fingerprint() == fp  # not regenerated
