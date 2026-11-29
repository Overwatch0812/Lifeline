"""The "distill model API" that backend/ai.py calls (DISTILL_URL). Standard library only, no pip needed.

Start (keep this window open):
    python model_service/serve.py                  -> http://127.0.0.1:11500/analyze
Then start the backend with:
    Mac:          DISTILL_URL=http://127.0.0.1:11500/analyze python backend/server.py
    Windows (PS): $env:DISTILL_URL="http://127.0.0.1:11500/analyze"; python backend\\server.py

Contract (backend/ai.py):
    POST /analyze  {"id": "...", "text": "...", "lat": .., "lon": ..}
    200 -> {"urgency": 0-3, "category": "...", "summary": "...", "report": {full 8-field report}, "model_ms": 812}
GET /health -> {"ok": true, "llama": "..."}
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import lifeline_model as lm

PORT = int(os.environ.get("MODEL_SERVICE_PORT", "11500"))


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"ok": True, "llama": lm.LLAMA_URL, "safety_rules": lm.SAFETY_RULES})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/analyze":
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n > 20_000:
                return self._send(413, {"error": "too large"})
            body = json.loads(self.rfile.read(n) or b"{}")
            text = str(body.get("text", ""))[:2000]
        except (ValueError, TypeError):
            return self._send(400, {"error": "invalid JSON"})
        if not text.strip():
            return self._send(400, {"error": "empty text"})
        report, ms = lm.extract(text)
        out = lm.to_dashboard(report)
        out.update(report=report, model_ms=ms)
        print(f"[{ms:>5} ms] {out['urgency']} {out['category']:<8} {text[:60]!r}")
        self._send(200, out)

    def log_message(self, *args):   # quiet: we print our own line per request
        pass


if __name__ == "__main__":
    print(f"LifeLine model service on http://127.0.0.1:{PORT}/analyze  (model: {lm.LLAMA_URL})")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
