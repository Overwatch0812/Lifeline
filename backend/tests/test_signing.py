"""Warnings leave the laptop signed, and the signature covers everything but hops."""
import protocol
import signing


def _signed_part(line: str) -> tuple[str, str]:
    """Split a W line the way the phones do (WarningAuth.kt): text without hops, and the signature."""
    m = protocol.parse(line)
    body = "|".join(m.fields[:-1])
    return f"W|{m.id}|{body}", m.fields[-1]


def test_outgoing_warning_is_signed(client, gw):
    client.post("/api/warnings", json={"hazard": "FIRE", "action": "Leave building 4", "severity": "critical",
                                       "lat": 52.52, "lon": 13.405, "radius_m": 500})
    line = gw.outbox().json()["warnings"][0]
    text, sig = _signed_part(line)
    assert sig != "UNSIGNED" and len(sig) == 86
    assert signing.verify(text, sig)


def test_any_change_breaks_the_signature(client, gw):
    client.post("/api/warnings", json={"hazard": "FIRE", "action": "Leave", "lat": 1, "lon": 2})
    text, sig = _signed_part(gw.outbox().json()["warnings"][0])
    assert not signing.verify(text.replace("Leave", "Stay"), sig)
    assert not signing.verify(text.replace("CP-1", "CP-2"), sig)


def test_relayed_copy_keeps_a_valid_signature(client, gw):
    client.post("/api/warnings", json={"hazard": "FLOOD", "action": "Go uphill", "lat": 1, "lon": 2})
    line = gw.outbox().json()["warnings"][0]
    parts = line.split("|")
    parts[2] = "1"                                   # three relays later
    assert signing.verify(*_signed_part("|".join(parts)))


def test_public_key_endpoint_matches_the_signer(client):
    r = client.get("/api/public-key").json()
    assert r["public_key"] == signing.public_key_b64() and len(r["fingerprint"]) == 8


def test_keys_are_not_the_real_ones():
    # conftest sets a fixed TEST key and a temp key folder: tests never touch backend/.env or keys
    assert "lifeline-test-keys-" in str(signing.KEY_DIR)
    import base64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from conftest import TEST_SIGNING_KEY
    test_pub = Ed25519PrivateKey.from_private_bytes(base64.b64decode(TEST_SIGNING_KEY)).public_key()
    assert signing.public_key_b64() == base64.b64encode(test_pub.public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def test_signed_text_matches_the_app_test():
    """The exact bytes the laptop signs. WarningAuthTest.kt signs this same literal string, so laptop
    and phone are proven to agree on the format (Ed25519 itself is standard on both sides)."""
    import protocol
    w = protocol.Warning("CP-7", "FIRE", "Leave building 4 now", "critical", 52.52, 13.405, 500,
                         issued_at=1_800_000_000, ttl_s=3600)
    assert w.signed_part() == ("W|CP-7|1800000000|1800003600|1800000000|52.52000,13.40500,500|"
                               "FIRE|Leave building 4 now|critical")


def _fresh(monkeypatch, tmp_path, key_value=None):
    """Point signing at a temp .env and key folder, as on a new laptop."""
    monkeypatch.setattr(signing, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(signing, "KEY_DIR", tmp_path / "keys")
    monkeypatch.setattr(signing, "PUBLIC", tmp_path / "keys" / "warning_public.key")
    monkeypatch.setattr(signing, "LEGACY_PRIVATE", tmp_path / "keys" / "warning_private.pem")
    monkeypatch.setattr(signing, "_key", None)
    if key_value is None:
        monkeypatch.delenv("LIFELINE_SIGNING_KEY", raising=False)
    else:
        monkeypatch.setenv("LIFELINE_SIGNING_KEY", key_value)


def test_first_start_writes_the_key_into_env(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    (tmp_path / ".env").write_text("LIFELINE_GATEWAY_TOKEN=abc\nLIFELINE_SIGNING_KEY=\n", encoding="utf-8")
    fp = signing.fingerprint()
    text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "LIFELINE_GATEWAY_TOKEN=abc" in text                      # other settings untouched
    stored = [l for l in text.splitlines() if l.startswith("LIFELINE_SIGNING_KEY=")]
    assert len(stored) == 1 and len(stored[0]) > len("LIFELINE_SIGNING_KEY=") + 40
    assert (tmp_path / "keys" / "warning_public.key").read_text().strip() == signing.public_key_b64()
    # next start reads the same key back from .env
    _fresh(monkeypatch, tmp_path, stored[0].split("=", 1)[1])
    assert signing.fingerprint() == fp


def test_old_key_file_moves_into_env_unchanged(monkeypatch, tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    _fresh(monkeypatch, tmp_path)
    old = Ed25519PrivateKey.generate()
    (tmp_path / "keys").mkdir()
    (tmp_path / "keys" / "warning_private.pem").write_bytes(old.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    assert signing.public_key_b64() == signing.public_key_b64(old)   # same key: phones keep working
    assert not (tmp_path / "keys" / "warning_private.pem").exists()
    assert "LIFELINE_SIGNING_KEY=" in (tmp_path / ".env").read_text(encoding="utf-8")
