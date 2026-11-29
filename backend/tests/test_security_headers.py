"""Security headers on the dashboard (found by an Aikido scan: CSP missing / no fallback directive)."""
import pytest


@pytest.mark.parametrize("path", ["/", "/api/state", "/static/app.js", "/sw.js"])
def test_dashboard_has_a_strict_csp(client, path):
    r = client.get(path)
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp                     # fallback for every directive not listed
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert "https://tile.openstreetmap.org" in csp         # the map tiles still load
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"


def test_no_cookies_are_set(client):
    assert "set-cookie" not in client.get("/").headers
    assert "set-cookie" not in client.get("/api/state").headers


def test_gateway_answers_carry_the_headers_too(client, gw):
    assert gw.outbox().headers["x-content-type-options"] == "nosniff"
