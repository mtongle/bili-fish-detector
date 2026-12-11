#!/usr/bin/env python3
"""Build and smoke the internal API container, then remove it and its network."""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "packaging" / "internal" / "docker-compose.yml"
PROJECT = f"fish-internal-smoke-{os.getpid()}"
BASE = "http://127.0.0.1:18790"
API_KEY = "internal-docker-api-key"


def compose(*args: str) -> None:
    subprocess.run(
        ["docker", "compose", "--project-name", PROJECT, "-f", str(COMPOSE), *args],
        cwd=ROOT,
        check=True,
    )


def get_health() -> dict:
    with urllib.request.urlopen(BASE + "/health", timeout=5) as response:
        return json.load(response)


def post_score() -> dict:
    body = json.dumps({"comments": [{"id": "docker-mock-1", "text": "internal mock smoke"}]}).encode()
    req = urllib.request.Request(
        BASE + "/v1/score",
        data=body,
        headers={"Content-Type": "application/json", "X-API-Key": API_KEY},
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.load(response)


def main() -> int:
    try:
        compose("up", "--build", "--detach")
        deadline = time.monotonic() + 90
        health = None
        while time.monotonic() < deadline:
            try:
                health = get_health()
                break
            except (OSError, urllib.error.URLError, json.JSONDecodeError):
                time.sleep(1)
        if not isinstance(health, dict) or health.get("status") != "ok":
            raise AssertionError(f"Docker /health did not report status=ok: {health!r}")
        result = post_score()
        rows = result.get("results")
        if result.get("warnings") != [] or not isinstance(rows, list) or len(rows) != 1:
            raise AssertionError(f"unexpected Docker /v1/score response: {result!r}")
        row = rows[0]
        if set(row) != {"id", "p_fish", "model"} or row["model"] != "semantic_lgb":
            raise AssertionError(f"Docker score response fields changed: {row!r}")
        if not 0.0 <= float(row["p_fish"]) <= 1.0:
            raise AssertionError(f"invalid Docker score: {row!r}")
        print("INTERNAL DOCKER MOCK PASS: image built, /health and /v1/score verified.")
        print("The embedding response is synthetic; this does not verify a real embedding model.")
        return 0
    finally:
        compose("down", "--volumes", "--remove-orphans", "--rmi", "local")


if __name__ == "__main__":
    raise SystemExit(main())
