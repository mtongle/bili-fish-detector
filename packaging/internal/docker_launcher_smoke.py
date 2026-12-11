#!/usr/bin/env python3
"""Exercise the root Compose image's default launcher lifecycle with synthetic embeddings."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "packaging/internal/docker-launcher-compose.yml"
PROJECT = f"fish-launcher-smoke-{os.getpid()}"
EXPECTED_API_SHA = "9c9d5697feb72cf91596628dd15b15e0988c8957"
API_SOURCE = Path(os.environ.get("FISH_SMOKE_API_SOURCE", "")).expanduser()
CONFIG_SOURCE = Path(os.environ.get("FISH_SMOKE_CONFIG_SOURCE", "")).expanduser()
BASE = ""
COMPOSE_ENV = os.environ.copy()
DIAGNOSTICS = ROOT / "docker-launcher-diagnostics.txt"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def run_compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["docker", "compose", "--project-name", PROJECT, "-f", str(COMPOSE), *args],
        cwd=ROOT, env=COMPOSE_ENV, text=True, capture_output=True, check=False,
    )
    if check and result.returncode != 0:
        raise RuntimeError(
            f"docker compose {' '.join(args)} failed (exit {result.returncode}): {result.stderr[-3000:]}"
        )
    return result


def verify_api_source() -> None:
    if not API_SOURCE.is_file() or not CONFIG_SOURCE.is_file():
        raise FileNotFoundError(
            "FISH_SMOKE_API_SOURCE and FISH_SMOKE_CONFIG_SOURCE must point into the pinned API checkout"
        )
    api_root = API_SOURCE.resolve().parents[1]
    if CONFIG_SOURCE.resolve().parents[1] != api_root:
        raise ValueError("Docker launcher smoke API/config files must come from the same checkout")
    result = subprocess.run(
        ["git", "-C", str(api_root), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    )
    actual = result.stdout.strip()
    supplied = os.environ.get("FISH_SMOKE_API_SHA", "")
    if actual != EXPECTED_API_SHA or supplied != EXPECTED_API_SHA:
        raise AssertionError(
            f"Docker launcher smoke requires API {EXPECTED_API_SHA}; checkout={actual}, env={supplied}"
        )
    config = json.loads(CONFIG_SOURCE.read_text(encoding="utf-8"))
    if config.get("embedding_provider") != "openai":
        raise AssertionError("pinned API config must default to openai before Compose env override")
    print(f"Docker launcher API/config source: {actual} (same checkout)")


def get_json(path: str) -> tuple[int, dict]:
    with urllib.request.urlopen(BASE + path, timeout=8) as response:
        return response.status, json.load(response)


def score(key: str | None) -> tuple[int, dict]:
    body = json.dumps({"comments": [{"id": "docker-launcher-1", "text": "synthetic launcher smoke"}]}).encode()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-API-Key"] = key
    request = urllib.request.Request(BASE + "/v1/score", data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.status, json.load(response)


def service_exec(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run_compose("exec", "-T", "fish-detector", *args, check=check)


def wait_ready() -> dict:
    deadline = time.monotonic() + 100
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            code, health = get_json("/health")
            if code == 200 and health.get("status") == "ok":
                return health
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            last_error = exc
        time.sleep(1)
    diagnostics = run_compose("ps", "--all", check=False)
    logs = run_compose("logs", "--no-color", "fish-detector", check=False)
    inspection = inspect_container()
    container_logs = service_exec("sh", "-c", "for f in /data/logs/*; do echo ===$f; cat \"$f\"; done", check=False)
    config = service_exec("python", "-c",
                          "import json; from pathlib import Path; p=Path('/data/config.json'); d=json.loads(p.read_text()) if p.exists() else {}; d.pop('_api_key',None); d.pop('_emb_key',None); print(json.dumps(d,sort_keys=True))", check=False)
    safe_logs = re.sub(r"(?im)(FISH_API_KEY|FISH_EMB_KEY|api[_-]?key)\s*[=:]\s*\S+", r"\1=<redacted>", container_logs.stdout + container_logs.stderr)
    DIAGNOSTICS.write_text(
        "compose ps --all:\n" + diagnostics.stdout + diagnostics.stderr +
        "\ncompose logs fish-detector:\n" + logs.stdout + logs.stderr +
        "\ncontainer inspect:\n" + inspection +
        "\ncontainer /data/logs (redacted):\n" + safe_logs +
        "\ncontainer config (redacted):\n" + config.stdout + config.stderr +
        "\nlauncher environment contract:\nFISH_API_KEY=<redacted>\nFISH_CONFIG=/data/config.json\nFISH_RESOURCE_ROOT=/app\nFISH_SERVER_SCRIPT=/app/server/server_api.py\n",
        encoding="utf-8",
    )
    raise TimeoutError(
        f"Docker launcher did not serve shallow health: {last_error}\n"
        f"compose ps:\n{diagnostics.stdout}\n{diagnostics.stderr}\n"
        f"compose logs:\n{logs.stdout}\n{logs.stderr}"
    )


def inspect_container() -> str:
    container = run_compose("ps", "--all", "-q", "fish-detector", check=False).stdout.strip()
    if not container:
        return "no fish-detector container id"
    result = subprocess.run(
        ["docker", "inspect", "--format",
         "{{json .State}}\n{{json .Config.Env}}\n{{json .Config.Cmd}}\n{{json .Config.Entrypoint}}", container],
        text=True, capture_output=True, check=False,
    )
    text = result.stdout + result.stderr
    return text.replace("FISH_API_KEY=", "FISH_API_KEY=<redacted>").replace("FISH_EMB_KEY=", "FISH_EMB_KEY=<redacted>")


def run() -> None:
    verify_api_source()
    port = free_port()
    COMPOSE_ENV["FISH_SMOKE_PORT"] = str(port)
    COMPOSE_ENV["FISH_SMOKE_API_SOURCE"] = str(API_SOURCE.resolve())
    COMPOSE_ENV["FISH_SMOKE_CONFIG_SOURCE"] = str(CONFIG_SOURCE.resolve())
    global BASE
    BASE = f"http://127.0.0.1:{port}"

    print("Starting root Docker Compose default fish-detector launcher command.")
    run_compose("up", "--build", "--detach")
    health = wait_ready()
    embedding = health.get("embedding")
    if not isinstance(embedding, dict) or embedding.get("provider") != "ollama":
        raise AssertionError(f"FISH_EMBEDDING_PROVIDER=ollama did not reach API through launcher: {embedding!r}")
    print("Docker default entrypoint /health=200, API provider=ollama: PASS")

    status_result = service_exec("fish-detector", "status", "--json")
    status = json.loads(status_result.stdout)
    for field in ("process_alive", "api_ready", "embedding_ready"):
        if status.get(field) is not True:
            raise AssertionError(f"Docker launcher status {field} is not true: {status!r}")
    print("Docker fish-detector status --json process/api/embedding ready: PASS")
    processes = service_exec("python", "-c", "import pathlib; rows=[]; [rows.append(f'{p.name}:'+p.joinpath('cmdline').read_bytes().replace(bytes([0]),b' ').decode(errors='replace')) for p in pathlib.Path('/proc').iterdir() if p.name.isdigit() and p.joinpath('cmdline').exists()]; print('\\n'.join(rows))")
    if processes.returncode != 0 or ("fish_launcher" not in processes.stdout and "fish-detector" not in processes.stdout):
        raise AssertionError(f"Docker process table does not show the launcher entrypoint: {processes.stdout} {processes.stderr}")
    print("Docker process table confirms fish-detector launcher owns the API child: PASS")

    key_result = service_exec("python", "-c",
                              "from pathlib import Path; print(Path('/data/secrets/api_key').read_text().strip())")
    api_key = key_result.stdout.strip()
    if not api_key:
        raise AssertionError("launcher-generated API key is empty")
    mode_result = service_exec("python", "-c",
                               "import os,stat; print(stat.S_IMODE(os.stat('/data/secrets/api_key').st_mode))")
    try:
        key_mode = int(mode_result.stdout.strip(), 10)
    except ValueError as exc:
        raise AssertionError("cannot inspect launcher-generated API key permissions") from exc
    if key_mode != 0o600:
        raise AssertionError(f"launcher-generated API key mode is {oct(key_mode)}, expected 0600")
    print("Docker generated API key is readable to the container owner and mode 0600; key not logged: PASS")

    code, deep = get_json("/health?deep=1")
    probe = deep.get("embedding_probe")
    if code != 200 or deep.get("status") != "ok" or not isinstance(probe, dict) or probe.get("ok") is not True:
        raise AssertionError(f"Docker deep readiness failed: {deep!r}")
    try:
        score(None)
    except urllib.error.HTTPError as exc:
        if exc.code != 401:
            raise AssertionError(f"Docker unauthenticated score returned {exc.code}") from exc
    else:
        raise AssertionError("Docker unauthenticated score unexpectedly succeeded")
    code, result = score(api_key)
    rows = result.get("results")
    if code != 200 or result.get("warnings") != [] or not isinstance(rows, list) or len(rows) != 1:
        raise AssertionError(f"Docker authenticated score failed: {result!r}")
    if set(rows[0]) != {"id", "p_fish", "model"} or rows[0]["model"] != "semantic_lgb":
        raise AssertionError(f"Docker score response fields changed: {rows[0]!r}")
    print("Docker /health?deep=1, /v1/score 401/200: PASS")

    duplicate = service_exec("fish-detector", "start")
    if duplicate.returncode != 0 or "reused: True" not in duplicate.stdout:
        raise AssertionError(f"Docker duplicate start did not reuse API: {duplicate.stdout} {duplicate.stderr}")
    print("Docker duplicate start reuse: PASS")

    stop = service_exec("fish-detector", "stop")
    if stop.returncode != 0:
        raise AssertionError(f"Docker launcher stop failed: {stop.stderr}")
    print("Docker launcher stop command: PASS")

    container = run_compose("ps", "-q", "fish-detector").stdout.strip()
    deadline = time.monotonic() + 15
    while container and time.monotonic() < deadline:
        state = subprocess.run(
            ["docker", "inspect", "--format", "{{.State.Running}}", container],
            text=True, capture_output=True, check=False,
        )
        if state.returncode == 0 and state.stdout.strip() == "false":
            break
        time.sleep(0.5)
    else:
        raise AssertionError("Docker default entrypoint remained running after launcher stop")

    code = (
        "import json,subprocess; from pathlib import Path; "
        "r=subprocess.run(['fish-detector','status','--json'],capture_output=True,text=True); "
        "d=json.loads(r.stdout); "
        "assert not d.get('process_alive') and not d.get('api_ready') and not d.get('embedding_ready'), d; "
        "assert not Path('/data/run/server.pid').exists(); "
        "assert not Path('/data/run/embedder.pid').exists(); print('stopped/no-pid')"
    )
    after = run_compose("run", "--rm", "--no-deps", "-T", "--entrypoint", "python",
                        "fish-detector", "-c", code)
    if "stopped/no-pid" not in after.stdout:
        raise AssertionError("Docker stopped state or PID cleanup was not verified")
    print("Docker stop left no owned API process or PID files: PASS")
    print("Synthetic embeddings only; no real Ollama, ONNX inference, or GPU acceleration was tested.")


def main() -> int:
    try:
        run()
        return 0
    finally:
        run_compose("down", "--volumes", "--remove-orphans", "--rmi", "local", check=False)


if __name__ == "__main__":
    raise SystemExit(main())
