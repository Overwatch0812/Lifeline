"""Gateway over Wi-Fi: other devices reach only the gateway endpoints, never the dashboard."""
import time

import pytest
from fastapi.testclient import TestClient

import server
from conftest import TOKEN, sign_line


@pytest.fixture
def phone_on_wifi():
    return TestClient(server.app, client=("192.168.137.42", 50000))


def test_gateway_works_over_wifi_with_the_token(phone_on_wifi):
    r = phone_on_wifi.post("/gateway/ingest", json={"message": sign_line(f"M|B313-7|4|{int(time.time())}|52.5,13.4|over wifi")},
                           headers={"X-Gateway-Token": TOKEN})
    assert r.status_code == 200
    assert phone_on_wifi.get("/gateway/outbox", headers={"X-Gateway-Token": TOKEN}).status_code == 200


def test_wrong_token_over_wifi_is_refused(phone_on_wifi):
    r = phone_on_wifi.post("/gateway/ingest", json={"message": "H|17B9-9|17B9|80|1"},
                           headers={"X-Gateway-Token": "wrong"})
    assert r.status_code == 401


@pytest.mark.parametrize("method,path,body", [
    ("get", "/", None),
    ("get", "/api/state", None),
    ("post", "/api/warnings", {"hazard": "FIRE", "action": "leave", "lat": 1, "lon": 1, "radius_m": 100}),
    ("post", "/api/clear-data", {"confirm": "CLEAR"}),
    ("get", "/docs", None),
])
def test_dashboard_is_refused_from_other_devices(phone_on_wifi, method, path, body):
    r = getattr(phone_on_wifi, method)(path, json=body) if body else getattr(phone_on_wifi, method)(path)
    assert r.status_code == 403


def test_no_token_configured_means_no_wifi_gateway(phone_on_wifi, monkeypatch):
    monkeypatch.setattr(server, "GATEWAY_TOKEN", "")
    r = phone_on_wifi.post("/gateway/ingest", json={"message": "H|17B9-9|17B9|80|1"})
    assert r.status_code == 403


def test_this_laptop_still_gets_the_dashboard(client):
    assert client.get("/api/state").status_code == 200
