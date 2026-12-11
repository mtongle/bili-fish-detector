#!/usr/bin/env python3
"""Build and smoke the internal API container, then remove it and its network."""

from __future__ import annotations

import json
import hashlib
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
DIAGNOSTICS = ROOT / "docker-api-diagnostics.txt"
EXPECTED_API_SHA = "9c9d5697feb72cf91596628dd15b15e0988c8957"
API_SOURCE = Path(os.environ.get("FISH_SMOKE_API_SOURCE", str(ROOT / "server/server_api.py"))).resolve()
CONFIG_SOURCE = Path(os.environ.get("FISH_SMOKE_CONFIG_SOURCE", str(ROOT / "server/config.example.json"))).resolve()


def compose(*args: str) -> None:
    subprocess.run(
        ["docker", "compose", "--project-name", PROJECT, "-f", str(COMPOSE), *args],
        cwd=ROOT,
        check=True,
    )


def get_health(path: str = "/health") -> dict:
    with urllib.request.urlopen(BASE + path, timeout=8) as response:
        return json.load(response)


def collect_diagnostics(outcome: str) -> None:
    rows = [f"Outcome: {outcome}", f"API source: {API_SOURCE}",
            f"Config source: {CONFIG_SOURCE}", f"API pin: {EXPECTED_API_SHA}"]
    for args in (("ps", "--all"), ("logs", "--no-color")):
        result = subprocess.run(
            ["docker", "compose", "--project-name", PROJECT, "-f", str(COMPOSE), *args],
            cwd=ROOT, text=True, capture_output=True, check=False,
        )
        rows.extend(["docker compose " + " ".join(args), result.stdout, result.stderr])
    DIAGNOSTICS.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    print(DIAGNOSTICS.read_text(encoding="utf-8"), flush=True)


def post_score() -> dict:
    body = json.dumps({"comments": [{"id": "docker-mock-1", "text": "internal mock smoke"}]}).encode()
    req = urllib.request.Request(
        BASE + "/v1/score",
        data=body,
        headers={"Content-Type": "application/json", "X-API-Key": API_KEY},
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.load(response)


def assert_openai_key_required() -> None:
    result = subprocess.run(
        [
            "docker", "compose", "--project-name", PROJECT, "-f", str(COMPOSE),
            "run", "--rm", "--no-deps", "-e", "FISH_EMB_PROVIDER=openai", "fish-server",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    output = result.stdout + result.stderr
    if result.returncode == 0 or "missing FISH_EMB_KEY" not in output:
        raise AssertionError(
            "openai provider without FISH_EMB_KEY did not fail validation: "
            f"exit={result.returncode}, output={output[-2000:]}"
        )


def main() -> int:
    for name, path in (("FISH_SMOKE_API_SOURCE", API_SOURCE),
                       ("FISH_SMOKE_CONFIG_SOURCE", CONFIG_SOURCE)):
        if not path.is_file():
            raise FileNotFoundError(
                f"{name} must point to the integrated API source in this packaging tree")
    api_root = API_SOURCE.resolve().parents[1]
    if CONFIG_SOURCE.resolve().parents[1] != api_root:
        raise ValueError("API and config smoke sources must come from the same integrated checkout")
    pinned_config = json.loads(CONFIG_SOURCE.read_text(encoding="utf-8"))
    if pinned_config.get("embedding_provider") != "openai":
        raise AssertionError("integrated config.example.json must pin openai for the env override test")
    api_digest = hashlib.sha256(API_SOURCE.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    expected_digest = "20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62"
    config_digest = hashlib.sha256(CONFIG_SOURCE.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    expected_config_digest = "91da73b4951e8e5545460adece85881fec75eadd258cfdddf99bd56ab1c28488"
    expected_api_sha = os.environ.get("FISH_SMOKE_API_SHA", EXPECTED_API_SHA)
    if api_digest != expected_digest or config_digest != expected_config_digest or expected_api_sha != EXPECTED_API_SHA:
        raise AssertionError(f"integrated API source digest mismatch: api={api_digest}, config={config_digest}")
    packaging_sha = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    print(f"Integrated API source commit pin: {EXPECTED_API_SHA}; packaging SHA: {packaging_sha}")
    print("Pinned config says openai; Compose explicitly overrides it to ollama.")
    try:
        compose("up", "--build", "--detach")
        assert_openai_key_required()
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
        embedding = health.get("embedding")
        if not isinstance(embedding, dict) or embedding.get("provider") != "ollama":
            raise AssertionError(
                f"FISH_EMB_PROVIDER=ollama did not reach API /health: {embedding!r}")
        deep_health = get_health("/health?deep=1")
        probe = deep_health.get("embedding_probe")
        if deep_health.get("status") != "ok" or not isinstance(probe, dict) or probe.get("ok") is not True:
            raise AssertionError(f"live embedding readiness probe failed: {deep_health!r}")
        result = post_score()
        rows = result.get("results")
        if result.get("warnings") != [] or not isinstance(rows, list) or len(rows) != 1:
            raise AssertionError(f"unexpected Docker /v1/score response: {result!r}")
        row = rows[0]
        if set(row) != {"id", "p_fish", "model"} or row["model"] != "semantic_lgb":
            raise AssertionError(f"Docker score response fields changed: {row!r}")
        if not 0.0 <= float(row["p_fish"]) <= 1.0:
            raise AssertionError(f"invalid Docker score: {row!r}")
        print("INTERNAL DOCKER MOCK PASS: Ollama needs no key; openai rejects a missing key.")
        print("FISH_EMB_PROVIDER=ollama reached /health; /v1/score was verified.")
        print("/health?deep=1 reached the synthetic embedding service successfully.")
        print("The embeddings are synthetic; this does not verify real Ollama, GPU, or model inference.")
        collect_diagnostics("PASS; synthetic embedding provider")
        return 0
    except Exception as exc:
        try:
            collect_diagnostics(f"FAIL: {type(exc).__name__}: {exc}")
        except Exception as diagnostics_error:
            print(f"Could not collect Docker API diagnostics: {diagnostics_error}", flush=True)
        raise
    finally:
        compose("down", "--volumes", "--remove-orphans", "--rmi", "local")


if __name__ == "__main__":
    raise SystemExit(main())
