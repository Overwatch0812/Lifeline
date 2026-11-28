"""
Queue a test warning on the running gateway_monitor.py; the gateway phone picks it up within ~3 s
and floods it through the mesh.

  python tools/send_warning.py "Flood – move to high ground"
  python tools/send_warning.py "Gas leak near school" --hazard GAS --severity critical
"""
import argparse
import json
import sys
import urllib.error
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("text", help="what people should do")
ap.add_argument("--hazard", default="ALERT", help="e.g. FLOOD, FIRE, GAS (default ALERT)")
ap.add_argument("--severity", default="high", help="e.g. low, high, critical (default high)")
ap.add_argument("--port", type=int, default=8000)
a = ap.parse_args()

body = json.dumps({"text": a.text, "hazard": a.hazard, "severity": a.severity}).encode()
req = urllib.request.Request(f"http://127.0.0.1:{a.port}/test/warn", body,
                             {"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=5) as r:
        print("queued:", json.load(r)["queued"])
except urllib.error.URLError as e:
    sys.exit(f"gateway_monitor.py is not running on port {a.port}: {e}")
