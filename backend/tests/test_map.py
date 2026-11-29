"""Live phone positions (heartbeats) and the map's offline tile cache."""
import time

import pytest


NOW = int(time.time())


def phone(client, name):
    return next(p for p in client.get("/api/state").json()["phones"] if p["phone"] == name)


def test_heartbeat_with_gps_puts_the_phone_on_the_map(client, gw):
    assert gw.send(f"H|17B9-1|5|17B9|{NOW}|81|1|18.52043,73.85674,9").status_code == 200
    p = phone(client, "17B9")
    assert (p["lat"], p["lon"], p["accuracy_m"], p["located_at"]) == (18.52043, 73.85674, 9, NOW)
    assert p["battery"] == 81


def test_no_fix_keeps_the_last_position(client, gw):
    gw.send(f"H|17B9-1|5|17B9|{NOW}|81|1|18.52043,73.85674,9")
    gw.send(f"H|17B9-2|5|17B9|{NOW + 30}|80|1|")                 # GPS lost
    assert phone(client, "17B9")["lat"] == 18.52043


def test_old_app_heartbeat_still_works(client, gw):
    assert gw.send(f"H|B313-1|5|B313|{NOW}|50|2").status_code == 200
    p = phone(client, "B313")
    assert p["battery"] == 50 and p["lat"] is None


def test_an_older_heartbeat_never_moves_the_phone_back(client, gw):
    gw.send(f"H|17B9-2|5|17B9|{NOW}|80|1|18.6,73.9,5")
    gw.send(f"H|17B9-1|5|17B9|{NOW - 60}|81|1|18.5,73.8,5")     # arrives late through the mesh
    assert phone(client, "17B9")["lat"] == 18.6


@pytest.mark.parametrize("bad", ["999,13.4", "abc,def", "18.5", "nan,nan"])
def test_impossible_positions_are_ignored(client, gw, bad):
    gw.send(f"H|17B9-1|5|17B9|{NOW}|81|1|{bad}")
    assert phone(client, "17B9")["lat"] is None


def test_report_without_gps_fix_has_no_position(client, gw):
    assert gw.send(f"M|17B9-5|5|{NOW}||help at the gate").status_code == 200
    inc = client.get("/api/state").json()["incidents"][0]
    assert inc["lat"] is None and inc["text"] == "help at the gate"


def test_service_worker_for_offline_tiles_is_served(client):
    r = client.get("/sw.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    assert "tile.openstreetmap.org" in r.text

