"""Urgency rating: the keyword fallback, and falling back when the model is down."""
import pytest

import ai


@pytest.mark.parametrize("text,urgency,category", [
    ("Fire in building 4, two people trapped", 3, "fire"),
    ("Man down near the gate, not breathing", 3, "medical"),
    ("Aag lagi hai, bachao", 3, "fire"),
    ("Water rising, flood in the basement", 2, "flood"),
    ("We need water and food", 1, "other"),
    ("All fine here, just checking in", 0, "other"),
])
def test_keyword_rating(text, urgency, category):
    r = ai.analyze("T-1", text, None, None)
    assert (r["urgency"], r["category"], r["source"]) == (urgency, category, "keywords")


def test_reads_the_model_service_answer(monkeypatch):
    """The exact shape model_service/serve.py returns, with its extra fields."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    answer = {"urgency": 3, "category": "fire", "summary": "2 people · trapped · at building 4",
              "report": {"urgency": "CRITICAL", "people": 2, "trapped": True, "hazard": "fire"}, "model_ms": 7098}
    got = {}

    class Fake(BaseHTTPRequestHandler):
        def do_POST(self):
            got.update(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            data = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    monkeypatch.setattr(ai, "DISTILL_URL", f"http://127.0.0.1:{srv.server_port}/analyze")
    r = ai.analyze("B313-1", "Fire in building 4, two people trapped", 52.5, 13.4)
    srv.server_close()
    assert got == {"id": "B313-1", "text": "Fire in building 4, two people trapped", "lat": 52.5, "lon": 13.4}
    assert (r["urgency"], r["category"], r["source"]) == (3, "fire", "ai")
    assert r["summary"].startswith("2 people") and json.loads(r["raw"])["report"]["people"] == 2


def test_model_down_falls_back_and_says_so(monkeypatch):
    monkeypatch.setattr(ai, "DISTILL_URL", "http://127.0.0.1:9/analyze")   # nothing listens there
    r = ai.analyze("T-2", "Fire on floor 2", None, None)
    assert r["source"] == "keywords" and r["urgency"] == 3
    assert r["summary"].startswith("AI unavailable")
