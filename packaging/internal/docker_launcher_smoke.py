#!/usr/bin/env python3
"""Exercise the root Compose image's default launcher lifecycle with synthetic embeddings."""

from __future__ import annotations

import hashlib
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
API_SOURCE = Path(os.environ.get("FISH_SMOKE_API_SOURCE", str(ROOT / "server/server_api.py"))).expanduser().resolve()
CONFIG_SOURCE = Path(os.environ.get("FISH_SMOKE_CONFIG_SOURCE", str(ROOT / "server/config.example.json"))).expanduser().resolve()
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
            "integrated server/server_api.py and server/config.example.json are required"
        )
    api_root = API_SOURCE.resolve().parents[1]
    if CONFIG_SOURCE.resolve().parents[1] != api_root:
        raise ValueError("Docker launcher smoke API/config files must come from the same checkout")
    actual = hashlib.sha256(API_SOURCE.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    config_digest = hashlib.sha256(CONFIG_SOURCE.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    expected_api_digest = "20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62"
    expected_config_digest = "91da73b4951e8e5545460adece85881fec75eadd258cfdddf99bd56ab1c28488"
    supplied = os.environ.get("FISH_SMOKE_API_SHA", EXPECTED_API_SHA)
    if actual != expected_api_digest or config_digest != expected_config_digest or supplied != EXPECTED_API_SHA:
        raise AssertionError(
            f"Docker launcher smoke requires API {EXPECTED_API_SHA} file digests; api={actual}, config={config_digest}, env={supplied}"
        )
    config = json.loads(CONFIG_SOURCE.read_text(encoding="utf-8"))
    if config.get("embedding_provider") != "openai":
        raise AssertionError("pinned API config must default to openai before Compose env override")
    packaging_sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                                   check=True, capture_output=True, text=True).stdout.strip()
    print(f"Docker launcher API/config source: API pin {EXPECTED_API_SHA}, packaging {packaging_sha} (integrated tree)")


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
    raise TimeoutError(f"Docker launcher did not serve shallow health: {last_error}")


def inspect_container() -> str:
    container = run_compose("ps", "--all", "-q", "fish-detector", check=False).stdout.strip()
    if not container:
        return "no fish-detector container id"
    result = subprocess.run(["docker", "inspect", container],
                            text=True, capture_output=True, check=False)
    if result.returncode:
        return result.stderr
    item = json.loads(result.stdout)[0]
    cfg = item["Config"]
    env = {}
    for row in cfg.get("Env", []):
        name, _, value = row.partition("=")
        if name.startswith("FISH_"):
            env[name] = "<redacted>" if any(part in name.upper() for part in ("KEY", "SECRET", "TOKEN")) else value
    return json.dumps({"State": item["State"], "Env": env, "Cmd": cfg.get("Cmd"),
                       "Entrypoint": cfg.get("Entrypoint"), "Mounts": item.get("Mounts")}, indent=2)


def collect_diagnostics(outcome: str) -> None:
    ps = run_compose("ps", "--all", check=False)
    logs = run_compose("logs", "--no-color", "fish-detector", check=False)
    code = r'''
import json
from pathlib import Path
secrets = []
for path in Path('/data/secrets').glob('*'):
    if path.is_file():
        value = path.read_text(encoding='utf-8', errors='replace').strip()
        if value: secrets.append(value)
def redact(value):
    if isinstance(value, dict):
        return {k: ('<redacted>' if any(p in k.lower() for p in ('key','secret','token')) else redact(v)) for k,v in value.items()}
    if isinstance(value, list): return [redact(v) for v in value]
    if isinstance(value, str):
        for secret in secrets: value = value.replace(secret, '<redacted>')
    return value
print('Runtime identity: installed Python console script fish-detector / fish_launcher; native artifacts use PyInstaller.')
for path in sorted(Path('/data/logs').glob('*')):
    if path.is_file(): print(str(path) + ':\n' + redact(path.read_text(encoding='utf-8', errors='replace')))
path = Path('/data/config.json')
print('launcher config: ' + json.dumps(redact(json.loads(path.read_text())) if path.exists() else {}, sort_keys=True))
'''
    data = run_compose("run", "--rm", "--no-deps", "-T", "--entrypoint", "python",
                       "fish-detector", "-c", code, check=False)
    content = (f"Outcome: {outcome}\ncompose ps --all:\n{ps.stdout}{ps.stderr}\n"
               f"compose logs --no-color fish-detector:\n{logs.stdout}{logs.stderr}\n"
               f"docker inspect State/ExitCode/Health/Env/Cmd/Mounts:\n{inspect_container()}\n"
               f"persistent data diagnostics (redacted):\n{data.stdout}{data.stderr}\n")
    content = re.sub(r"(?im)(FISH_API_KEY|FISH_EMB_KEY|api[_-]?key)\s*[=:]\s*\S+", r"\1=<redacted>", content)
    DIAGNOSTICS.write_text(content, encoding="utf-8")
    print(content, flush=True)


def run() -> None:
    verify_api_source()
    port = free_port()
    COMPOSE_ENV["FISH_SMOKE_PORT"] = str(port)
    COMPOSE_ENV["FISH_SMOKE_API_SOURCE"] = str(API_SOURCE.resolve())
    COMPOSE_ENV["FISH_SMOKE_CONFIG_SOURCE"] = str(CONFIG_SOURCE.resolve())
    packaging_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                    check=True, capture_output=True, text=True).stdout.strip()
    COMPOSE_ENV["FISH_SOURCE_SHA"] = packaging_sha
    global BASE
    BASE = f"http://127.0.0.1:{port}"

    print("Starting root Docker Compose default fish-detector launcher command.")
    run_compose("up", "--build", "--detach")
    health = wait_ready()
    embedding = health.get("embedding")
    if not isinstance(embedding, dict) or embedding.get("provider") != "ollama":
        raise AssertionError(f"FISH_EMBEDDING_PROVIDER=ollama did not reach API through launcher: {embedding!r}")
    print("Docker default entrypoint /health=200, API provider=ollama: PASS")
    if health.get("version") != "2.0.0" or embedding.get("model") != "embeddinggemma-2:latest":
        raise AssertionError(f"Docker health version/model differs from integrated API: {health!r}")
    resolved = service_exec("python", "-c",
        "import os; from fish_launcher.entry import server_script; assert not os.environ.get('FISH_SERVER_SCRIPT'); assert not os.environ.get('FISH_API_SOURCE_ROOT'); p=server_script(); assert str(p)=='/app/server/server_api.py', p; print(p)")
    print(f"Docker default server path {resolved.stdout.strip()}; no FISH_SERVER_SCRIPT/FISH_API_SOURCE_ROOT: PASS")
    manifest_result = service_exec("cat", "/app/SOURCE_MANIFEST.json")
    manifest = json.loads(manifest_result.stdout)
    if manifest["sources"].get("packaging") != packaging_sha or manifest["sources"].get("api") != EXPECTED_API_SHA:
        raise AssertionError(f"Docker source provenance mismatch: {manifest!r}")
    if manifest.get("launcher_runtime_tree_sha256") != "74ac41a13e179e9abb9b5c180a0e7c71e8649492694606b8a2f4e4ab79a652d8":
        raise AssertionError("Docker launcher runtime tree attestation differs from reviewed runtime")
    for path in (API_SOURCE, CONFIG_SOURCE):
        relative = "server/" + path.name
        expected_digest = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        if manifest["api_files_sha256"].get(relative) != expected_digest:
            raise AssertionError(f"Image API source differs from pinned checkout: {relative}")
    print("Docker image contains exact pinned API/config; no runtime API bind mount: PASS")

    status_result = service_exec("fish-detector", "status", "--json")
    status = json.loads(status_result.stdout)
    for field in ("process_alive", "api_ready", "embedding_ready"):
        if status.get(field) is not True:
            raise AssertionError(f"Docker launcher status {field} is not true: {status!r}")
    print("Docker fish-detector status --json process/api/embedding ready: PASS")
    processes = service_exec("python", "-c", "import json,pathlib; p=json.loads(pathlib.Path('/data/run/server.pid').read_text()); c=pathlib.Path('/proc/'+str(p['pid'])+'/cmdline').read_bytes().replace(bytes([0]),b' ').decode(); assert '--serve-api' in c and 'fish_launcher' in c and p['marker'] in c and p['token'] in c; print('launcher-owned python -m fish_launcher --serve-api verified (ownership token not logged)')")
    if processes.returncode != 0:
        raise AssertionError(f"Docker API process identity was not verified: {processes.stderr}")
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

    container = run_compose("ps", "--all", "-q", "fish-detector").stdout.strip()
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
        collect_diagnostics("PASS; synthetic embedding lifecycle")
        return 0
    except Exception as exc:
        collect_diagnostics(f"FAIL: {type(exc).__name__}: {exc}")
        raise
    finally:
        run_compose("down", "--volumes", "--remove-orphans", "--rmi", "local", check=False)


if __name__ == "__main__":
    raise SystemExit(main())
