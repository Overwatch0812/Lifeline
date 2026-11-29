"""The backend end to end: gateway phone in, dashboard API out."""
import time

import history
import protocol
from conftest import sign_line, wait_for

NOW = int(time.time())


def report(n=1, text="Fire in building 4, two people trapped", phone="B313"):
    return f"M|{phone}-{n}|4|{NOW}|52.52,13.405|{text}"


def incident(client, id_):
    return next((i for i in client.get("/api/state").json()["incidents"] if i["id"] == id_), None)


# ------------------------------------------------------------------ gateway token

def test_gateway_needs_the_token(client):
    line = {"message": report()}
    assert client.post("/gateway/ingest", json=line).status_code == 401
    assert client.post("/gateway/ingest", json=line, headers={"X-Gateway-Token": "wrong"}).status_code == 401
    assert client.get("/gateway/outbox").status_code == 401
    assert client.get("/gateway/outbox", headers={"X-Gateway-Token": "wrong"}).status_code == 401
    assert client.get("/api/state").json()["incidents"] == []


def test_right_token_is_accepted(gw):
    assert gw.send(report()).status_code == 200
    assert gw.outbox().status_code == 200


# ------------------------------------------------------------------ reports

def test_report_is_stored_rated_and_deduplicated(client, gw):
    assert gw.send(report()).json() == {"ok": True, "new": True}
    assert gw.send(report()).json() == {"ok": True, "new": False}      # catch-up resend
    state = client.get("/api/state").json()
    assert len(state["incidents"]) == 1
    i = state["incidents"][0]
    assert (i["phone"], i["status"], i["lat"], i["hops_left"]) == ("B313", "new", 52.52, 4)
    assert wait_for(lambda: incident(client, "B313-1")["urgency"] == 3)
    i = incident(client, "B313-1")
    assert (i["ai_category"], i["urgency_src"]) == ("fire", "keywords")


def test_raw_line_body_also_works(client, gw):
    r = client.post("/gateway/ingest", content=sign_line(report(2)), headers=gw.headers)
    assert r.status_code == 200 and incident(client, "B313-2")


def test_bad_input_is_rejected(client, gw):
    assert gw.send("garbage").status_code == 400
    r = client.post("/gateway/ingest", content="{not json", headers=gw.headers)
    assert r.status_code == 400


def test_warning_lines_from_the_mesh_are_ignored(client, gw):
    fake = "W|CP-99|4|1|2|3|52.5,13.4,500|FIRE|Run|critical|UNSIGNED"
    assert gw.send(fake).json()["ignored"]
    assert client.get("/api/state").json()["warnings"] == []


# ------------------------------------------------------------------ phones and confirmations

def test_heartbeat_registers_phone(client, gw):
    gw.send(f"H|17B9-5|5|17B9|{NOW}|93|1")
    state = client.get("/api/state").json()
    assert state["phones_active"] == 1
    assert {k: state["phones"][0][k] for k in ("phone", "battery", "peers")} == {"phone": "17B9", "battery": 93, "peers": 1}


def test_ack_counts_once_per_phone(client, gw):
    wid = client.post("/api/warnings", json={"hazard": "FIRE", "action": "Leave", "lat": 52.5, "lon": 13.4}).json()["id"]
    assert gw.send(f"A|B313-9|4|{wid}|B313|{NOW}").json()["new"] is True
    assert gw.send(f"A|B313-10|4|{wid}|B313|{NOW}").json()["new"] is False   # second tap
    gw.send(f"A|17B9-9|5|{wid}|17B9|{NOW}")
    w = client.get("/api/state").json()["warnings"][0]
    assert w["confirmed"] == 2


# ------------------------------------------------------------------ warnings out

def test_warning_reaches_the_outbox_as_a_valid_line(client, gw):
    r = client.post("/api/warnings", json={"hazard": "FIRE", "action": "Leave | building 4",
                                            "severity": "critical", "lat": 52.52, "lon": 13.405, "radius_m": 500})
    assert r.status_code == 200 and r.json()["id"] == "CP-1"
    lines = gw.outbox().json()["warnings"]
    assert len(lines) == 1
    m = protocol.parse(lines[0])
    assert m.type == "W" and m.id == "CP-1" and "Leave / building 4" in m.fields
    assert client.get("/api/state").json()["warnings"][0]["picked_up_at"] is not None
    assert client.get("/api/state").json()["gateway"]["online"] is True


def test_warning_ids_count_up(client):
    body = {"hazard": "FLOOD", "action": "Go uphill", "lat": 1, "lon": 2}
    ids = [client.post("/api/warnings", json=body).json()["id"] for _ in range(3)]
    assert ids == ["CP-1", "CP-2", "CP-3"]


def test_bad_warnings_are_rejected(client):
    good = {"hazard": "FIRE", "action": "Leave", "severity": "high", "lat": 52.5, "lon": 13.4, "radius_m": 500}
    for change in ({"lat": 999}, {"lon": -181}, {"severity": "panic"}, {"action": ""}, {"hazard": ""},
                   {"radius_m": 10}, {"action": "x" * 201}):
        assert client.post("/api/warnings", json={**good, **change}).status_code == 422, change


# ------------------------------------------------------------------ dashboard actions

def test_status_changes(client, gw):
    gw.send(report())
    assert client.patch("/api/incidents/B313-1", json={"status": "dispatched"}).status_code == 200
    assert incident(client, "B313-1")["status"] == "dispatched"
    assert client.patch("/api/incidents/B313-1", json={"status": "banana"}).status_code == 422
    assert client.patch("/api/incidents/NOPE-1", json={"status": "resolved"}).status_code == 404


def test_trace_lists_what_happened(client, gw):
    gw.send(report())
    gw.send(report())
    client.patch("/api/incidents/B313-1", json={"status": "resolved"})
    events = [e["event"] for e in client.get("/api/trace/B313-1").json()["events"]]
    assert events[-3:] == ["report_received", "duplicate", "incident_status"]


def test_briefing_mentions_critical_reports(client, gw):
    gw.send(report())
    assert wait_for(lambda: incident(client, "B313-1")["urgency"] == 3)
    b = client.get("/api/briefing").json()
    assert "1 open incident(s), 1 critical" in b["text"] and "B313" in b["text"]


# ------------------------------------------------------------------ clear test data

def test_clear_needs_confirmation(client):
    assert client.post("/api/clear-data", json={}).status_code == 422
    assert client.post("/api/clear-data", json={"confirm": "yes"}).status_code == 422


def test_clear_empties_reports_and_warnings_but_keeps_phones(client, gw):
    gw.send(report())
    gw.send(f"H|17B9-5|5|17B9|{NOW}|93|1")
    wid = client.post("/api/warnings", json={"hazard": "FIRE", "action": "Leave", "lat": 1, "lon": 2}).json()["id"]
    gw.send(f"A|17B9-6|5|{wid}|17B9|{NOW}")
    r = client.post("/api/clear-data", json={"confirm": "CLEAR"}).json()
    assert r["cleared"] == {"acks": 1, "warnings": 1, "incidents": 1}
    assert r["archived_log"] and (history.EVENTS.parent / r["archived_log"]).exists()
    s = client.get("/api/state").json()
    assert s["incidents"] == s["warnings"] == []
    # connected phones are live state, not test data: they stay, with their battery
    assert {p["phone"] for p in s["phones"]} == {"B313", "17B9"} and s["phones_active"] == 2
    assert next(p for p in s["phones"] if p["phone"] == "17B9")["battery"] == 93
    # phones remember CP-1 as seen: the next warning must not reuse that id
    assert client.post("/api/warnings", json={"hazard": "FIRE", "action": "Leave", "lat": 1, "lon": 2}).json()["id"] == "CP-2"


# ------------------------------------------------------------------ dashboard files

def test_dashboard_files_are_served_fresh(client):
    for path in ("/", "/static/app.js", "/static/style.css", "/static/fonts/fonts.css", "/static/favicon.svg"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["cache-control"] == "no-cache", path
    assert 'id="clear-data"' in client.get("/").text
