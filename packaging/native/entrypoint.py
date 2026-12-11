"""PyInstaller entrypoint for the fish_launcher package."""

import os
import subprocess
import sys
import time
from pathlib import Path
from runpy import run_module


def _patch_windows_process_lookup() -> None:
    if os.name != "nt":
        return
    import fish_launcher.lifecycle as lifecycle
    import fish_launcher.processes as processes

    def command_line(pid: int, *, runner=None) -> str | None:
        script = f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=5, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        output = result.stdout or ""
        return output.strip() or None

    original_terminate = processes.terminate_owned

    def terminate(record: dict, *, timeout: float = 5.0, sleeper=time.sleep) -> None:
        return original_terminate(record, timeout=timeout, command_reader=command_line, sleeper=sleeper)

    processes.process_command_line = command_line
    processes.terminate_owned = terminate
    lifecycle.terminate_owned = terminate


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    _patch_windows_process_lookup()
    if getattr(sys, "frozen", False):
        resources = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)).resolve()
        os.environ.setdefault("FISH_RESOURCE_ROOT", str(resources))
        os.environ.setdefault("FISH_SERVER_SCRIPT", str(resources / "server/server_api.py"))
        os.environ.setdefault("FISH_MODEL_PATH", str(resources / "model/semantic_lgb.json"))
    run_module("fish_launcher", run_name="__main__", alter_sys=True)
