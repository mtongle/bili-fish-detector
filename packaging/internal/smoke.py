#!/usr/bin/env python3
"""Smoke the existing API through an internal one-folder test build."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

API_KEY = "internal-smoke-api-key"
EMBED_KEY = "internal-smoke-embedding-key"


class MockEmbeddingHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):  # noqa: N802
        if self.path != "/v1/embeddings":
            self.send_error(404)
            return
        if self.headers.get("Authorization") != f"Bearer {EMBED_KEY}":
            self.send_error(401)
            return
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length))
        inputs = payload.get("input")
        if payload.get("model") != "embeddinggemma-2:latest" or not isinstance(inputs, list):
            self.send_error(400)
            return
        data = [
            {"index": index, "embedding": [1.0] + [0.01] * 767}
            for index, _ in enumerate(inputs)
        ]
        body = json.dumps({"data": data}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request_json(url: str, *, api_key: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if api_key is not None:
        headers["X-API-Key"] = api_key
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=5) as response:
        return response.status, json.load(response)


def package_checksums(bundle: Path) -> Path:
    rows = []
    for path in sorted(p for p in bundle.rglob("*") if p.is_file()):
        hasher = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                hasher.update(chunk)
        digest = hasher.hexdigest()
        rows.append(f"{digest}  {path.relative_to(bundle).as_posix()}")
    target = bundle.parent / f"{bundle.name}-SHA256SUMS"
    target.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return target


def smoke(bundle: Path) -> None:
    binary_name = "fish-server-internal-smoke.exe" if os.name == "nt" else "fish-server-internal-smoke"
    executable = bundle / binary_name
    if not executable.is_file():
        raise FileNotFoundError(f"internal PyInstaller executable not found: {executable}")

    mock = ThreadingHTTPServer(("127.0.0.1", 0), MockEmbeddingHandler)
    mock_port = int(mock.server_address[1])
    mock_thread = threading.Thread(target=mock.serve_forever, daemon=True)
    mock_thread.start()
    app_port = free_port()
    env = os.environ.copy()
    for key in (
        "FISH_CONFIG", "FISH_API_KEY", "FISH_EMB_KEY", "FISH_API_BASE",
        "FISH_EMB_MODEL", "FISH_EMB_PROVIDER", "FISH_EMBEDDING_PROVIDER",
        "FISH_HOST", "FISH_PORT", "FISH_MODEL_PATH",
    ):
        env.pop(key, None)
    env.update({
        "FISH_API_KEY": API_KEY,
        "FISH_EMB_KEY": EMBED_KEY,
        "FISH_EMB_PROVIDER": "openai",
        "FISH_API_BASE": f"http://127.0.0.1:{mock_port}/v1",
        "FISH_HOST": "127.0.0.1",
        "FISH_PORT": str(app_port),
    })
    process = subprocess.Popen([str(executable)], cwd=bundle, env=env)
    base_url = f"http://127.0.0.1:{app_port}"
    try:
        deadline = time.monotonic() + 60
        health = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"internal API process exited with code {process.returncode}")
            try:
                _, health = request_json(base_url + "/health")
                break
            except (OSError, urllib.error.URLError, json.JSONDecodeError):
                time.sleep(0.25)
        if not isinstance(health, dict) or health.get("status") != "ok":
            raise AssertionError(f"/health did not report status=ok: {health!r}")

        try:
            request_json(
                base_url + "/v1/score",
                body={"comments": [{"id": "unauthorized", "text": "smoke"}]},
            )
        except urllib.error.HTTPError as exc:
            if exc.code != 401:
                raise AssertionError(f"unauthenticated score returned HTTP {exc.code}") from exc
        else:
            raise AssertionError("unauthenticated score unexpectedly succeeded")

        status, result = request_json(
            base_url + "/v1/score",
            api_key=API_KEY,
            body={"comments": [{"id": "mock-1", "text": "internal mock smoke"}]},
        )
        if status != 200 or result.get("warnings") != []:
            raise AssertionError(f"unexpected score response: {status} {result!r}")
        rows = result.get("results")
        if not isinstance(rows, list) or len(rows) != 1:
            raise AssertionError(f"score returned an invalid result list: {rows!r}")
        row = rows[0]
        if set(row) != {"id", "p_fish", "model"} or row["id"] != "mock-1":
            raise AssertionError(f"score fields changed: {row!r}")
        if row["model"] != "semantic_lgb" or not 0.0 <= float(row["p_fish"]) <= 1.0:
            raise AssertionError(f"invalid score: {row!r}")
        print("INTERNAL MOCK PASS: /health, 401 auth, and /v1/score using synthetic 768d embeddings")
        print("This verifies API/package wiring only; it does not verify real model inference.")
        print(f"bundle checksums: {package_checksums(bundle)}")
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        mock.shutdown()
        mock.server_close()
        mock_thread.join(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", required=True, type=Path)
    args = parser.parse_args()
    smoke(args.bundle.expanduser().resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
