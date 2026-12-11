"""CI-only OpenAI-compatible embedding stub; never used for real inference."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path != "/health":
            self.send_error(404)
            return
        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        if self.path != "/v1/embeddings":
            self.send_error(404)
            return
        if self.headers.get("Authorization") != "Bearer internal-docker-mock-key":
            self.send_error(401)
            return
        size = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(size))
        if payload.get("model") != "embeddinggemma-2:latest":
            self.send_error(400)
            return
        inputs = payload.get("input")
        if not isinstance(inputs, list):
            self.send_error(400)
            return
        data = [
            {"index": i, "embedding": [1.0] + [0.01] * 767}
            for i, _ in enumerate(inputs)
        ]
        body = json.dumps({"data": data}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 3000), Handler).serve_forever()
