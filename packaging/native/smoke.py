#!/usr/bin/env python3
"""Exercise a frozen one-folder launcher against a synthetic embedding service."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "launcher"))
from fish_launcher.config import Layout, default_config  # noqa: E402
from fish_launcher.lifecycle import _env_for_child  # noqa: E402

API_SHA_FILE = ROOT / "packaging/api-source.sha"
BASE_SHA_FILE = ROOT / "packaging/base-source.sha"
LAUNCHER_SHA_FILE = ROOT / "packaging/launcher-source.sha"
LAUNCHER_RUNTIME_SHA_FILE = ROOT / "packaging/launcher-runtime-source.sha"
LAUNCHER_EVIDENCE_SHA_FILE = ROOT / "packaging/launcher-evidence-source.sha"
LAUNCHER_RUNTIME_TREE_FILE = ROOT / "packaging/launcher-runtime-tree.sha256"
MODEL_TAG = "embeddinggemma-2:latest"


class SyntheticOllamaHandler(BaseHTTPRequestHandler):
    """Deterministic fake Ollama/OpenAI-compatible endpoint for protocol smoke only."""

    protocol_version = "HTTP/1.1"
    authorization: list[str | None] = []

    def _reply(self, code: int, value: dict) -> None:
        body = json.dumps(value, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path == "/api/tags":
            self._reply(200, {"models": [{"name": MODEL_TAG}]})
        elif self.path == "/api/ps":
            self._reply(200, {"models": [{"name": MODEL_TAG}]})
        else:
            self._reply(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if self.path != "/v1/embeddings":
            self._reply(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        self.authorization.append(self.headers.get("Authorization"))
        payload = json.loads(self.rfile.read(length))
        if payload.get("model") != MODEL_TAG:
            self._reply(400, {"error": "wrong model"})
            return
        values = payload.get("input")
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list):
            self._reply(400, {"error": "input must be text or a list"})
            return
        vector = [1.0] + [0.0] * 767
        self._reply(200, {
            "object": "list", "model": MODEL_TAG,
            "data": [
                {"object": "embedding", "index": index, "embedding": vector}
                for index, _ in enumerate(values)
            ],
        })

    def log_message(self, fmt, *args):
        return


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request_json(url: str, *, key: str | None = None, payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["X-API-Key"] = key
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status, json.load(response)


def run_cli(executable: Path, command: str, env: dict[str, str], work_dir: Path, *,
            timeout: int = 45) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(executable), *command.split()], cwd=work_dir, env=env,
        text=True, encoding="utf-8", errors="replace",
        capture_output=True, timeout=timeout, check=False,
    )


def status_json(executable: Path, env: dict[str, str], work_dir: Path, *,
                expected_alive: bool) -> dict:
    result = run_cli(executable, "status --json", env, work_dir)
    try:
        value = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"status --json did not emit JSON: rc={result.returncode}, stdout={result.stdout!r}, stderr={result.stderr!r}"
        ) from exc
    if value.get("process_alive") is not expected_alive:
        raise AssertionError(f"status process_alive mismatch: rc={result.returncode}, status={value!r}")
    if expected_alive:
        for field in ("api_ready", "embedding_ready"):
            if value.get(field) is not True:
                raise AssertionError(f"status {field} is not true: {value!r}")
    elif value.get("api_ready") is not False or value.get("embedding_ready") is not False:
        raise AssertionError(f"stopped status still reports readiness: {value!r}")
    return value


def verify_checksum_manifest(bundle: Path) -> None:
    manifest = bundle / "SHA256SUMS"
    if not manifest.is_file():
        raise FileNotFoundError(f"bundle checksum manifest is missing: {manifest}")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        target = bundle / relative
        hasher = hashlib.sha256()
        with target.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(chunk)
        if hasher.hexdigest() != digest:
            raise AssertionError(f"checksum mismatch for {relative}")


def _make_writable(root: Path) -> None:
    for path in sorted(root.rglob("*"), key=lambda item: len(item.parts)):
        try:
            path.chmod(stat.S_IMODE(path.stat().st_mode) | 0o700 if path.is_dir() else
                       stat.S_IMODE(path.stat().st_mode) | 0o600)
        except OSError:
            pass
    try:
        root.chmod(0o700)
    except OSError:
        pass


def _assert_pins(bundle: Path) -> Path:
    expected = {
        "API_SOURCE_SHA": API_SHA_FILE.read_text(encoding="ascii").strip(),
        "BASE_SOURCE_SHA": BASE_SHA_FILE.read_text(encoding="ascii").strip(),
        "LAUNCHER_SOURCE_SHA": LAUNCHER_SHA_FILE.read_text(encoding="ascii").strip(),
        "LAUNCHER_RUNTIME_SOURCE_SHA": LAUNCHER_RUNTIME_SHA_FILE.read_text(encoding="ascii").strip(),
    }
    if LAUNCHER_EVIDENCE_SHA_FILE.read_text(encoding="ascii").strip() != expected["LAUNCHER_SOURCE_SHA"]:
        raise AssertionError("launcher evidence provenance pin differs from final launcher pin")
    for name, value in expected.items():
        if len(value) != 40 or any(character not in "0123456789abcdef" for character in value):
            raise AssertionError(f"{name} is not a full commit SHA")
    for name, value in expected.items():
        actual = (bundle / name).read_text(encoding="ascii").strip()
        if actual != value:
            raise AssertionError(f"{name} {actual} != expected {value}")
    source = (bundle / "SOURCE_SHA").read_text(encoding="ascii").strip()
    if not source:
        raise AssertionError("bundle does not record its packaging source SHA")
    return bundle


def _check_response(base_url: str, expected_provider: str, api_key: str) -> None:
    code, health = request_json(base_url + "/health")
    embedding = health.get("embedding")
    if code != 200 or health.get("status") != "ok" or not isinstance(embedding, dict):
        raise AssertionError(f"shallow health failed: {health!r}")
    if embedding.get("provider") != expected_provider or health.get("model", {}).get("loaded") is not True:
        raise AssertionError(f"health provider/model mismatch: {health!r}")
    print(f"FROZEN /health liveness + model-loaded ({expected_provider}): PASS")

    code, deep = request_json(base_url + "/health?deep=1")
    probe = deep.get("embedding_probe")
    if code != 200 or deep.get("status") != "ok" or not isinstance(probe, dict) or probe.get("ok") is not True:
        raise AssertionError(f"deep embedding readiness failed: {deep!r}")
    print("FROZEN /health?deep=1 synthetic embedding readiness: PASS")

    try:
        request_json(base_url + "/v1/score", payload={"comments": [{"id": "unauth", "text": "smoke"}]})
    except urllib.error.HTTPError as exc:
        if exc.code != 401:
            raise AssertionError(f"unauthenticated /v1/score returned HTTP {exc.code}") from exc
    else:
        raise AssertionError("unauthenticated /v1/score unexpectedly succeeded")
    code, scored = request_json(
        base_url + "/v1/score", key=api_key,
        payload={"comments": [{"id": "frozen-1", "text": "synthetic frozen smoke"}]},
    )
    rows = scored.get("results")
    if code != 200 or scored.get("warnings") != [] or not isinstance(rows, list) or len(rows) != 1:
        raise AssertionError(f"authenticated /v1/score failed: {scored!r}")
    row = rows[0]
    if set(row) != {"id", "p_fish", "model"} or row["id"] != "frozen-1" or row["model"] != "semantic_lgb":
        raise AssertionError(f"/v1/score response contract mismatch: {row!r}")
    if not 0.0 <= float(row["p_fish"]) <= 1.0:
        raise AssertionError(f"score outside [0,1]: {row!r}")
    print("FROZEN /v1/score without key=401 and with key=200: PASS")


def _stop_and_check(executable: Path, env: dict[str, str], work_dir: Path, data_dir: Path) -> None:
    stopped = run_cli(executable, "stop", env, work_dir)
    if stopped.returncode != 0:
        raise AssertionError(f"stop failed: {stopped.stdout} {stopped.stderr}")
    final = status_json(executable, env, work_dir, expected_alive=False)
    for pid_file in (data_dir / "run/server.pid", data_dir / "run/embedder.pid"):
        if pid_file.exists():
            raise AssertionError(f"stop left a PID record: {pid_file}")
    print(f"FROZEN stop/no PID record remains: PASS (alive={final.get('process_alive')})")


def _start_error(result: subprocess.CompletedProcess[str], data_dir: Path) -> str:
    logs = []
    for name in ("logs/launcher.log", "logs/server.log"):
        path = data_dir / name
        if path.is_file():
            logs.append(f"{path}:\n{path.read_text(encoding='utf-8', errors='replace')}")
    return f"rc={result.returncode}\nstdout={result.stdout}\nstderr={result.stderr}\n" + "\n".join(logs)


def smoke(bundle: Path) -> None:
    bundle = _assert_pins(bundle)
    binary = "fish-detector.exe" if os.name == "nt" else "fish-detector"
    source_executable = bundle / binary
    if not source_executable.is_file():
        raise FileNotFoundError(f"frozen launcher executable not found: {source_executable}")
    source_root = bundle / "_internal"
    if not (source_root / "server/server_api.py").is_file():
        source_root = bundle
    for relative in ("server/server_api.py", "model/semantic_lgb.json", "embedded/fish_embedded/trees.py"):
        if not (source_root / relative).is_file():
            raise FileNotFoundError(f"required frozen resource is missing: {source_root / relative}")
    runtime_hash = LAUNCHER_RUNTIME_TREE_FILE.read_text(encoding="ascii").strip()
    if (bundle / "LAUNCHER_RUNTIME_TREE_SHA256").read_text(encoding="ascii").strip() != runtime_hash:
        raise AssertionError("launcher runtime tree metadata mismatch")
    verify_checksum_manifest(bundle)

    temp_parent = Path(tempfile.mkdtemp(prefix="fish detector frozen 包 "))
    install_dir = temp_parent / "只读 安装目录 with spaces"
    data_dir = temp_parent / "用户 数据目录 with spaces"
    work_dir = temp_parent / "工作 目录 中文"
    shutil.copytree(bundle, install_dir)
    work_dir.mkdir(parents=True)
    executable = install_dir / binary
    resources = install_dir / "_internal"
    if not (resources / "server/server_api.py").is_file():
        resources = install_dir
    api_script = resources / "server/server_api.py"
    if os.name != "nt":
        for path in install_dir.rglob("*"):
            path.chmod(0o555 if path.is_dir() else stat.S_IMODE(path.stat().st_mode) & ~0o222)
        install_dir.chmod(0o555)

    provider = ThreadingHTTPServer(("127.0.0.1", 0), SyntheticOllamaHandler)
    provider_port = int(provider.server_address[1])
    provider_thread = threading.Thread(target=provider.serve_forever, daemon=True)
    provider_thread.start()
    api_port = free_port()
    base_url = f"http://127.0.0.1:{api_port}"

    env = os.environ.copy()
    for name in (
        "FISH_CONFIG", "FISH_API_KEY", "FISH_EMB_KEY", "FISH_API_BASE", "FISH_EMB_MODEL",
        "FISH_EMB_PROVIDER", "FISH_EMBEDDING_PROVIDER", "FISH_OLLAMA_BASE", "FISH_HOST",
        "FISH_PORT", "FISH_MODEL_PATH", "FISH_RESOURCE_ROOT", "FISH_SERVER_SCRIPT",
        "FISH_EMBEDDED_ALLOW_DOWNLOAD", "FISH_EMBEDDED_OFFLINE", "FISH_EMBEDDED_MODEL_DIR",
    ):
        env.pop(name, None)
    env.pop("FISH_API_SOURCE_ROOT", None)
    env.update({
        "FISH_DATA_DIR": str(data_dir),
        "FISH_API_BASE": f"http://127.0.0.1:{provider_port}/v1",
        "FISH_OLLAMA_BASE": f"http://127.0.0.1:{provider_port}",
        "FISH_EMB_MODEL": MODEL_TAG,
        "FISH_HOST": "127.0.0.1", "FISH_PORT": str(api_port),
        "FISH_RESOURCE_ROOT": str(resources),
        "FISH_MODEL_PATH": str(resources / "model/semantic_lgb.json"),
    })
    data_dir.mkdir(parents=True)
    config = default_config()
    config.update({
        "embedding_provider": "openai",
        "api_base": env["FISH_API_BASE"],
        "embedding_model": MODEL_TAG,
        "host": "127.0.0.1", "port": api_port,
    })
    (data_dir / "config.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    try:
        # A persisted openai config wins over API-only FISH_EMB_PROVIDER; the launcher
        # translates the selected provider to the API child environment.
        persisted_env = dict(env)
        persisted_env.update({"FISH_EMB_KEY": "synthetic-client-key", "FISH_EMB_PROVIDER": "ollama"})
        started = run_cli(executable, "start", persisted_env, work_dir, timeout=90)
        if started.returncode != 0:
            raise AssertionError(f"persisted-provider start failed: {_start_error(started, data_dir)}")
        persisted = json.loads((data_dir / "config.json").read_text(encoding="utf-8"))
        if persisted.get("embedding_provider") != "openai" or "provider" in persisted:
            raise AssertionError(f"API config contains invalid provider fields: {persisted!r}")
        key_path = data_dir / "secrets/api_key"
        if not key_path.is_file():
            raise FileNotFoundError(f"launcher did not generate service key at {key_path}")
        if os.name != "nt" and stat.S_IMODE(key_path.stat().st_mode) != 0o600:
            raise AssertionError(f"service API key permissions are not 0600: {oct(stat.S_IMODE(key_path.stat().st_mode))}")
        api_key = key_path.read_text(encoding="utf-8").strip()
        if not api_key:
            raise AssertionError("launcher generated an empty service API key")
        status = status_json(executable, persisted_env, work_dir, expected_alive=True)
        if status.get("provider") != "openai":
            raise AssertionError(f"persisted openai provider was not selected: {status!r}")
        if SyntheticOllamaHandler.authorization[-1] != "Bearer synthetic-client-key":
            raise AssertionError(f"OpenAI mock did not receive client key: {SyntheticOllamaHandler.authorization!r}")
        _check_response(base_url, "openai", api_key)
        duplicate = run_cli(executable, "start", persisted_env, work_dir, timeout=30)
        if duplicate.returncode != 0 or "reused: True" not in duplicate.stdout:
            raise AssertionError(f"duplicate start did not reuse process: {duplicate.stdout} {duplicate.stderr}")
        print("FROZEN duplicate start reuse: PASS")
        _stop_and_check(executable, persisted_env, work_dir, data_dir)
        print("FROZEN persisted config, API config field, 0600 key, and API-only env isolation: PASS")

        # The launcher selector takes precedence over persisted config and translates to API provider.
        ollama_env = dict(env)
        ollama_env.update({
            "FISH_EMBEDDING_PROVIDER": "ollama", "FISH_EMB_PROVIDER": "openai",
            "FISH_EMB_KEY": "",
        })
        started = run_cli(executable, "start", ollama_env, work_dir, timeout=90)
        if started.returncode != 0:
            raise AssertionError(f"environment-provider start failed: {_start_error(started, data_dir)}")
        persisted = json.loads((data_dir / "config.json").read_text(encoding="utf-8"))
        if persisted.get("embedding_provider") != "ollama" or "provider" in persisted:
            raise AssertionError(f"launcher did not persist only API provider field: {persisted!r}")
        status = status_json(executable, ollama_env, work_dir, expected_alive=True)
        if status.get("provider") != "ollama":
            raise AssertionError(f"FISH_EMBEDDING_PROVIDER did not override persisted openai: {status!r}")
        if SyntheticOllamaHandler.authorization[-1] is not None:
            raise AssertionError(f"keyless Ollama sent Authorization: {SyntheticOllamaHandler.authorization!r}")
        _check_response(base_url, "ollama", api_key)
        duplicate = run_cli(executable, "start", ollama_env, work_dir, timeout=30)
        if duplicate.returncode != 0 or "reused: True" not in duplicate.stdout:
            raise AssertionError(f"Ollama duplicate start did not reuse process: {duplicate.stdout} {duplicate.stderr}")
        print("FROZEN FISH_EMBEDDING_PROVIDER=ollama overrides config; API provider=ollama, no provider key: PASS")
        _stop_and_check(executable, ollama_env, work_dir, data_dir)

        # Validate the embedded-to-sidecar API mapping, then prove missing weights fail closed.
        with patch.dict(os.environ, {"FISH_EMBEDDING_PROVIDER": "embedded"}, clear=True):
            mapped = _env_for_child(
                Layout.from_env({"FISH_DATA_DIR": str(data_dir)}), default_config(),
                api_key="synthetic-api-key", emb_key="synthetic-sidecar-key",
                api_base="http://127.0.0.1:8791/v1", model=MODEL_TAG, provider="embedded",
            )
        if mapped.get("FISH_EMB_PROVIDER") != "openai" or mapped.get("FISH_API_BASE") != "http://127.0.0.1:8791/v1":
            raise AssertionError(f"embedded sidecar mapping changed: {mapped!r}")
        print("embedded mapping to API openai + sidecar /v1: PASS (launcher adapter contract)")
        embedded_env = dict(ollama_env)
        embedded_env.update({
            "FISH_EMBEDDING_PROVIDER": "embedded",
            "FISH_EMBEDDED_MODEL_DIR": str(data_dir / "models/missing-int8"),
            "FISH_EMBEDDED_OFFLINE": "1",
        })
        for attempt in (1, 2):
            result = run_cli(executable, "start", embedded_env, work_dir, timeout=40)
            if result.returncode == 0:
                raise AssertionError("embedded start succeeded with missing offline int8 weights")
            model_dir = Path(embedded_env["FISH_EMBEDDED_MODEL_DIR"])
            if model_dir.exists() and any(model_dir.rglob("*.onnx")):
                raise AssertionError("embedded missing-model path downloaded model weights")
            if (data_dir / "run/embedder.pid").exists() or (data_dir / "run/server.pid").exists():
                raise AssertionError("embedded missing-model path left a launcher PID record")
            print(f"FROZEN embedded missing-model fail-closed/retry {attempt}: PASS")
        print("Synthetic embeddings only; no real Ollama, ONNX inference, or GPU acceleration was tested.")
        print(f"Frozen bundle SHA256SUMS verified: {bundle / 'SHA256SUMS'}")
    finally:
        subprocess.run([str(executable), "stop"], cwd=work_dir, env=env,
                       text=True, capture_output=True, timeout=25, check=False)
        provider.shutdown()
        provider.server_close()
        provider_thread.join(timeout=5)
        _make_writable(install_dir)
        shutil.rmtree(temp_parent, ignore_errors=True)


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: python packaging/native/smoke.py <one-folder-bundle>")
    smoke(Path(sys.argv[1]).expanduser().resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
