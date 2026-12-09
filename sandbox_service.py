"""Internal-only transport for the containerized sandbox worker."""

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from subprocess import SubprocessError

from sandbox import RETENTION, report, verify_volume


class SandboxHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def reply(self, status, data):
        payload = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        if self.path != "/run":
            self.reply(404, {"error": "Unknown route"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 256:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict) or set(body) != {"retention_days"}:
                raise ValueError
            days = body["retention_days"]
            if days is not None and (type(days) is not int or days not in RETENTION):
                raise ValueError
        except (ValueError, UnicodeError):
            self.reply(400, {"error": "Unsupported sandbox action"})
            return
        try:
            result = report(days)
        except (OSError, RuntimeError, SubprocessError, ValueError):
            self.reply(500, {"error": "Sandbox run failed"})
            return
        self.reply(200, result)

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, {"status": "ok"})
        else:
            self.reply(404, {"error": "Unknown route"})


if __name__ == "__main__":
    verify_volume()
    HTTPServer((os.environ.get("RCA_SANDBOX_BIND", "127.0.0.1"), 8090), SandboxHandler).serve_forever()
