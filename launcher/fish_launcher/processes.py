from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Callable

from .config import write_json_atomic
from .errors import LauncherError


def process_command_line(pid: int, *, runner: Callable | None = None) -> str | None:
    if pid <= 0:
        return None
    if sys.platform.startswith("linux"):
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
            return " ".join(part.decode(errors="replace") for part in raw.split(bytes([0]))).strip() or None
        except OSError:
            return None
    if os.name == "nt":
        ps = runner or subprocess.run
        script = f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"
        try:
            result = ps(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                        capture_output=True, text=True, timeout=5, check=False)
            if result.returncode == 0:
                return result.stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            return None
        return None
    ps = runner or subprocess.run
    try:
        result = ps(["ps", "-o", "command=", "-p", str(pid)],
                    capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def owned_process(record: dict, *, command_line: str | None = None) -> bool:
    pid = int(record.get("pid", 0))
    token = record.get("token")
    marker = record.get("marker")
    if not token or not marker:
        return False
    command_line = process_command_line(pid) if command_line is None else command_line
    return bool(command_line and token in command_line and marker in command_line)


def read_pid(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict) and int(value.get("pid", 0)) > 0:
            return value
    except (OSError, ValueError, json.JSONDecodeError):
        return {"invalid": True, "path": str(path)}
    return {"invalid": True, "path": str(path)}


def record_child(path: Path, pid: int, role: str, marker: str, token: str) -> dict:
    record = {"pid": int(pid), "role": role, "marker": marker, "token": token,
              "started_at": time.time()}
    write_json_atomic(path, record)
    return record


def new_child_identity(role: str) -> tuple[str, str]:
    return uuid.uuid4().hex, f"--fish-launcher-{role}"


def terminate_owned(record: dict, *, timeout: float = 5.0,
                    command_reader: Callable[[int], str | None] = process_command_line,
                    sleeper: Callable[[float], None] = time.sleep) -> None:
    pid = int(record.get("pid", 0))
    if not pid_alive(pid):
        return
    if not owned_process(record, command_line=command_reader(pid)):
        raise LauncherError(f"Refusing to stop PID {pid}: command/start token does not match this launcher.",
                            stage="stop_refused",
                            hint="Inspect the recorded PID and command manually; no process was signalled.")
    try:
        sent = False
        if os.name == "nt" and hasattr(signal, "CTRL_BREAK_EVENT"):
            try:
                os.kill(pid, signal.CTRL_BREAK_EVENT)
                sent = True
            except OSError:
                pass
        if not sent:
            os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        raise LauncherError(f"Could not send graceful stop to owned PID {pid}: {exc}", stage="stop") from exc
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return
        if not owned_process(record, command_line=command_reader(pid)):
            return
        sleeper(0.1)
    if not pid_alive(pid) or not owned_process(record, command_line=command_reader(pid)):
        return
    if os.name == "nt":
        result = subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                                capture_output=True, text=True, timeout=5, check=False)
        if result.returncode != 0:
            raise LauncherError(f"Windows termination fallback failed for PID {pid}: {result.stderr.strip()}",
                                stage="stop")
    else:
        os.kill(pid, signal.SIGKILL)
