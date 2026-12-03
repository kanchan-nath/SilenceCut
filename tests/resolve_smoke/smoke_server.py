#!/usr/bin/env python3
"""Minimal local HTTP server for Phase 0 Resolve Free bridge smoke test.

Run in Terminal before executing 01_bridge_ping.py inside DaVinci Resolve:
    python3 tests/resolve_smoke/smoke_server.py
"""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from datetime import datetime, timezone

HOST = "127.0.0.1"
PORT = 8420
POLL_COUNT = 0


class SmokeHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        global POLL_COUNT
        if self.path == "/smoke/ping":
            self._send_json(
                200,
                {
                    "ok": True,
                    "service": "silencecut-smoke-server",
                    "ts": datetime.now(timezone.utc).isoformat(),
                },
            )
            return

        if self.path.startswith("/bridge/next-command"):
            POLL_COUNT += 1
            print(f"[smoke_server] poll #{POLL_COUNT} from Resolve bridge")
            if POLL_COUNT == 1:
                self._send_json(
                    200,
                    {
                        "command_id": "cmd_smoke_1",
                        "action": "echo",
                        "payload": {"message": "Hello from SilenceCut smoke_server"},
                    },
                )
            else:
                self._send_json(200, {"command_id": None, "action": "noop"})
            return

        self._send_json(404, {"error": "not_found", "path": self.path})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = {"raw": raw}

        print(f"[smoke_server] POST {self.path}: {json.dumps(data)}")
        self._send_json(200, {"received": True, "path": self.path})

    def log_message(self, format: str, *args) -> None:
        return


if __name__ == "__main__":
    server = HTTPServer((HOST, PORT), SmokeHandler)
    print(f"SilenceCut smoke server listening on http://{HOST}:{PORT}")
    print("Waiting for Resolve internal script (01_bridge_ping.py)...")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped smoke server.")
