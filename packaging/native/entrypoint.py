"""PyInstaller entrypoint for the fish_launcher package."""

import os
import sys
from pathlib import Path
from runpy import run_module


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    if getattr(sys, "frozen", False):
        resources = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)).resolve()
        os.environ.setdefault("FISH_RESOURCE_ROOT", str(resources))
        os.environ.setdefault("FISH_SERVER_SCRIPT", str(resources / "server/server_api.py"))
        os.environ.setdefault("FISH_MODEL_PATH", str(resources / "model/semantic_lgb.json"))
    run_module("fish_launcher", run_name="__main__", alter_sys=True)
