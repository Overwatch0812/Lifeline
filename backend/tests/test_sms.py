"""Rescue-team SMS through Vonage, against a fake Vonage on 127.0.0.1 (never the real one)."""
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import history
import sms
from conftest import wait_for

RATING_AI = {"urgency": 3, "category": "fire", "summary": "2 people · trapped · at building 4", "source": "ai"}


@pytest.fixture
def vonage(monkeypatch):
    """A fake Vonage SMS API. .answer is what it replies; .got collects the form posts."""
    class State:
        got: list[dict] = []
        answer = {"message-count": "1", "messages": [{"status": "0", "message-id": "abc123"}]}

    class Fake(BaseHTTPRequestHandler):
        def do_POST(self):
            form = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            State.got.append({k: v[0] for k, v in form.items()})
            data = json.dumps(State.answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(sms, "API_URL", f"http://127.0.0.1:{srv.server_port}/sms/json")
    monkeypatch.setattr(sms, "API_KEY", "test-key")
    monkeypatch.setattr(sms, "API_SECRET", "test-secret")
    monkeypatch.setattr(sms, "TO", ["4915100000001"])
    monkeypatch.setattr(sms, "MIN_URGENCY", 0)
    monkeypatch.setattr(sms, "RETRY_DELAYS_S", (0, 0))
    monkeypatch.setattr(sms, "_sent_at", sms.deque())
    State.got = []
    yield State
    srv.shutdown()
    srv.server_close()


def events(kind, report_id):
    return [e for e in history.for_message(report_id) if e["event"] == kind]


def test_message_has_urgency_ai_reading_original_text_and_map_link():
    text = sms.compose("B313-165", "Fire in building 4,  two people trapped", 52.52, 13.405, RATING_AI)
    assert text.splitlines() == [
        "LifeLine CRITICAL report B313-165",
        "AI reading: fire, 2 people, trapped, at building 4",
        'Message: "Fire in building 4, two people trapped"',
        "Map: https://www.google.com/maps/search/?api=1&query=52.52000,13.40500",
    ]
    assert sms._gsm_safe(text)       # plain SMS, not the shorter unicode parts


def test_keyword_guess_is_not_called_ai_and_no_gps_is_said():
    text = sms.compose("B313-2", "help", None, None, {"urgency": 2, "category": "other", "source": "keywords"})
    assert "Keyword guess (AI not available): other" in text and "AI reading" not in text
    assert "Map: no GPS position in the report" in text and "HIGH" in text


def test_numbers_are_cleaned_and_junk_ignored():
    assert sms._numbers("+49 151 2345-6789, (91) 98123 45678, nonsense, ") == ["4915123456789", "919812345678"]


def test_new_report_is_sent_to_vonage(gw, vonage):
    assert gw.send("M|B313-900|5|1700000000|52.52,13.405|Fire in building 4, two people trapped").status_code == 200
    assert wait_for(lambda: events("sms_sent", "B313-900"))
    (post,) = vonage.got
    assert post["api_key"] == "test-key" and post["to"] == "4915100000001" and post["type"] == "text"
    assert "B313-900" in post["text"] and "google.com/maps" in post["text"] and "trapped" in post["text"]
    sent = events("sms_sent", "B313-900")[0]
    assert sent["to"] == "…0001" and sent["message_ids"] == ["abc123"]
    assert "test-secret" not in json.dumps(history.for_message("B313-900"))


def test_duplicate_report_is_not_sent_twice(gw, vonage):
    line = "M|B313-901|5|1700000000|52.52,13.405|Gas leak at the school"
    gw.send(line)
    assert wait_for(lambda: events("sms_sent", "B313-901"))
    gw.send(line.replace("|5|", "|4|", 1))
    time.sleep(0.3)
    assert len(vonage.got) == 1


def test_hindi_text_goes_as_unicode(gw, vonage):
    gw.send("M|B313-902|5|1700000000|52.52,13.405|आग लगी है, बचाओ")
    assert wait_for(lambda: vonage.got)
    assert vonage.got[0]["type"] == "unicode" and "बचाओ" in vonage.got[0]["text"]


def test_vonage_refusal_is_logged_not_retried(gw, vonage):
    vonage.answer = {"message-count": "1", "messages": [{"status": "9", "error-text": "Partner quota exceeded"}]}
    gw.send("M|B313-903|5|1700000000|52.52,13.405|Fire in the hall")
    assert wait_for(lambda: events("sms_failed", "B313-903"))
    assert "quota" in events("sms_failed", "B313-903")[0]["reason"] and len(vonage.got) == 1


def test_no_internet_is_retried_then_logged(gw, vonage, monkeypatch):
    monkeypatch.setattr(sms, "API_URL", "http://127.0.0.1:9/sms/json")     # nothing listens there
    gw.send("M|B313-904|5|1700000000|52.52,13.405|Fire in the hall")
    assert wait_for(lambda: events("sms_failed", "B313-904"), timeout=10)


def test_below_minimum_urgency_is_skipped(gw, vonage, monkeypatch):
    monkeypatch.setattr(sms, "MIN_URGENCY", 3)
    gw.send("M|B313-905|5|1700000000|52.52,13.405|All fine here, just checking in")
    assert wait_for(lambda: events("sms_skipped", "B313-905"))
    assert not vonage.got


def test_flood_is_capped_per_minute(gw, vonage, monkeypatch):
    monkeypatch.setattr(sms, "PER_MIN", 2)
    for n in range(4):
        gw.send(f"M|B313-91{n}|5|1700000000|52.52,13.405|Fire number {n}")
    assert wait_for(lambda: sum(len(events(k, f"B313-91{n}")) for n in range(4)
                                for k in ("sms_sent", "sms_skipped")) == 4)
    assert len(vonage.got) == 2


def test_off_without_settings(gw, client):
    assert not sms.enabled()
    assert client.get("/api/state").json()["sms"].startswith("not configured")
    assert client.post("/api/sms/test").status_code == 503


def test_test_sms_endpoint(client, vonage):
    assert client.post("/api/sms/test").json()["ok"]
    assert wait_for(lambda: vonage.got)
    assert vonage.got[0]["text"].startswith("LifeLine test")
