#!/usr/bin/env python3
"""Run the default source launcher against explicitly synthetic embeddings."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "launcher"))
from fish_launcher.processes import pid_alive  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, default=ROOT / "build/source-smoke-evidence.json")
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location("native_smoke", ROOT / "packaging/native/smoke.py")
    assert spec is not None and spec.loader is not None
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    provider = ThreadingHTTPServer(("127.0.0.1", 0), native.SyntheticOllamaHandler)
    thread = threading.Thread(target=provider.serve_forever, daemon=True)
    thread.start()
    with tempfile.TemporaryDirectory(prefix="fish-unified-source-") as temp:
        data = Path(temp) / "data"
        env = {name: value for name, value in os.environ.items() if not name.startswith("FISH_")}
        env.update({
            "FISH_DATA_DIR": str(data), "FISH_EMBEDDING_PROVIDER": "openai",
            "FISH_API_BASE": f"http://127.0.0.1:{provider.server_port}/v1",
            "FISH_EMB_MODEL": "embeddinggemma-2:latest", "FISH_EMB_KEY": "synthetic-only-client-key",
            "FISH_HOST": "127.0.0.1", "FISH_PORT": str(native.free_port()),
            "PYTHONPATH": str(ROOT / "launcher"),
        })
        command = [sys.executable, "-m", "fish_launcher"]
        steps = []

        def call(*parts: str):
            result = subprocess.run(command + list(parts), cwd=ROOT, env=env,
                                    capture_output=True, text=True, encoding="utf-8", timeout=75)
            steps.append({"command": command + list(parts), "exit_code": result.returncode})
            if result.returncode and parts[0] != "status":
                raise AssertionError(f"{parts}: {result.stdout} {result.stderr}")
            return result

        base = f"http://127.0.0.1:{env['FISH_PORT']}"
        evidence = {
            "packaging_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "server_path": str(ROOT / "server/server_api.py"),
            "api_script_sha256": hashlib.sha256((ROOT / "server/server_api.py").read_bytes()).hexdigest(),
            "absent_overrides": [name for name in ("FISH_SERVER_SCRIPT", "FISH_API_SOURCE_ROOT", "FISH_RESOURCE_ROOT", "FISH_MODEL_PATH") if name not in env],
            "embedding_evidence": "synthetic local deterministic vectors only; no real model or GPU claim",
        }
        pid = None
        try:
            resolved = subprocess.check_output([sys.executable, "-c",
                "from fish_launcher.entry import server_script; print(server_script())"], cwd=ROOT, env=env, text=True).strip()
            if Path(resolved) != ROOT / "server/server_api.py":
                raise AssertionError(f"default server path resolved outside unified tree: {resolved}")
            evidence["server_path"] = resolved
            call("start")
            pid = json.loads((data / "run/server.pid").read_text())["pid"]
            running = json.loads(call("status", "--json").stdout)
            assert all(running.get(field) is True for field in ("process_alive", "api_ready", "embedding_ready")), running
            _, health = native.request_json(base + "/health")
            _, deep = native.request_json(base + "/health?deep=1")
            assert health["version"] == "2.0.0" and health["embedding"]["provider"] == "openai", health
            assert health["embedding"]["model"] == "embeddinggemma-2:latest", health
            assert deep["embedding_probe"]["ok"] is True, deep
            key = (data / "secrets/api_key").read_text().strip()
            _, scored = native.request_json(base + "/v1/score", key=key,
                payload={"comments": [{"id": "unified-synthetic-1", "text": "synthetic source smoke"}]})
            assert scored["results"][0]["id"] == "unified-synthetic-1", scored
            assert "reused: True" in call("start").stdout
            call("stop")
            stopped = json.loads(call("status", "--json").stdout)
            assert not stopped["process_alive"] and not (data / "run/server.pid").exists(), stopped
            assert not pid_alive(pid), f"API PID {pid} remains alive after stop"
            evidence.update({
                "status": running, "health": health, "deep_health": deep, "score": scored,
                "duplicate_reused": True, "pid": pid, "stopped_status": stopped,
                "pid_record_removed": True, "pid_gone": True, "commands": steps,
            })
            args.evidence.parent.mkdir(parents=True, exist_ok=True)
            args.evidence.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n",
                                     encoding="utf-8", newline="\n")
            print(json.dumps(evidence, ensure_ascii=False), flush=True)
            print(f"SOURCE LAUNCHER PASS: {args.evidence}")
        finally:
            if (data / "run/server.pid").exists():
                call("stop")
            provider.shutdown()
            provider.server_close()
            thread.join(timeout=3)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
