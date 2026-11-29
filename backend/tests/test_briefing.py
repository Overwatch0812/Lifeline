"""Briefing: facts for Gemma, streaming, the cache and the template fallback."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import briefing

NOW = int(time.time())


@pytest.fixture(autouse=True)
def empty_cache():
    briefing._cache.clear()
    yield
    briefing._cache.clear()


@pytest.fixture
def fake_gemma(monkeypatch):
    """A stand-in llama-server that streams a fixed briefing the way the real one does (SSE)."""
    calls = []
    words = ["CRITICAL:\n", "Person not breathing, still NEW ", "[B313-1]\n", "MESH:\n", "1 phone active."]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):                                     # /health: "the model is up"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

        def do_POST(self):
            calls.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for w in words:
                chunk = {"choices": [{"delta": {"content": w}}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(briefing, "LLAMA_URL", f"http://127.0.0.1:{srv.server_port}/v1")
    yield calls, "".join(words)
    srv.shutdown()
    srv.server_close()


def critical_report(gw, n=1):
    gw.send(f"M|B313-{n}|4|{NOW}|52.52,13.405|my father is not breathing")


def test_facts_hold_ids_urgency_and_status(client, gw):
    from conftest import wait_for
    critical_report(gw)
    gw.send(f"M|17B9-2|5|{NOW}|52.5,13.4|we are safe")
    assert wait_for(lambda: any(i["urgency"] == 3 for i in client.get("/api/state").json()["incidents"]))
    import server
    f = briefing.facts(server.state())
    assert "[B313-1] CRITICAL, NOT YET HANDLED" in f and "[17B9-2]" in f and "my father is not breathing" in f
    assert f.index("[B313-1]") < f.index("[17B9-2]")          # most urgent first
    assert "gateway" in f


def test_stream_shows_gemma_text_with_adapter_off(client, gw, fake_gemma):
    calls, text = fake_gemma
    critical_report(gw)
    r = client.get("/api/briefing/stream")
    assert r.status_code == 200 and r.headers["x-briefing-source"].startswith("Gemma")
    assert r.text == text
    sent = calls[0]
    assert sent["stream"] is True and sent["lora"] == [{"id": 0, "scale": 0.0}]   # plain Gemma
    assert "B313-1" in sent["messages"][1]["content"]                             # facts reached it


def test_unchanged_picture_comes_from_the_cache(client, gw, fake_gemma):
    calls, text = fake_gemma
    critical_report(gw)
    client.get("/api/briefing/stream")
    r = client.get("/api/briefing/stream")
    assert r.text == text and r.headers.get("x-briefing-cached") == "1"
    assert len(calls) == 1                                    # Gemma was asked only once
    critical_report(gw, 2)                                    # something new: ask again
    client.get("/api/briefing/stream")
    assert len(calls) == 2


def test_no_model_falls_back_to_the_template(client, gw):
    critical_report(gw)                                       # conftest points LLAMA_URL at a dead port
    r = client.get("/api/briefing/stream")
    assert r.status_code == 200 and r.headers["x-briefing-source"].startswith("template")
    assert "1 open incident(s)" in r.text and "B313-1" in r.text
    j = client.get("/api/briefing").json()
    assert j["source"].startswith("template") and "1 open incident(s)" in j["text"]


def test_json_endpoint_uses_gemma_when_it_runs(client, gw, fake_gemma):
    _, text = fake_gemma
    critical_report(gw)
    j = client.get("/api/briefing").json()
    assert j["source"].startswith("Gemma") and j["text"] == text.strip()
