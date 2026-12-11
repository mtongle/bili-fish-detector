"""Stable subprocess interface for Python and PyInstaller one-folder entry points."""
from __future__ import annotations

import os
import runpy
import signal
import sys
from pathlib import Path

from .errors import LauncherError


def resource_roots() -> list[Path]:
    roots = []
    if os.environ.get("FISH_RESOURCE_ROOT"):
        roots.append(Path(os.environ["FISH_RESOURCE_ROOT"]).expanduser())
    if getattr(sys, "_MEIPASS", None):
        roots.append(Path(sys._MEIPASS))
    roots.extend([Path(__file__).resolve().parents[2], Path(sys.executable).resolve().parent])
    return roots


def server_script() -> Path:
    override = os.environ.get("FISH_SERVER_SCRIPT")
    if override:
        path = Path(override).expanduser().resolve()
        if path.is_file():
            return path
        raise LauncherError(f"FISH_SERVER_SCRIPT does not exist: {path}", stage="dependency",
                            hint="Point it to the packaged existing server/server_api.py.")
    for root in resource_roots():
        path = root / "server/server_api.py"
        if path.is_file():
            return path.resolve()
    raise LauncherError("Cannot locate the existing server/server_api.py.", stage="dependency",
                        hint="Set FISH_RESOURCE_ROOT or FISH_SERVER_SCRIPT; do not depend on the working directory.")


def install_embedded_import_path() -> None:
    for root in resource_roots():
        path = root / "embedded"
        if (path / "fish_embedded").is_dir():
            sys.path.insert(0, str(path))
            return


def child_command(role: str, token: str, marker: str) -> list[str]:
    mode = "--serve-api" if role == "api" else "--serve-embedder"
    if getattr(sys, "frozen", False):
        return [sys.executable, mode, marker, token]
    return [sys.executable, "-m", "fish_launcher", mode, marker, token]


def serve_api() -> int:
    path = server_script()
    install_embedded_import_path()
    for folder in (path.parent.parent, path.parent.parent / "embedded"):
        sys.path.insert(0, str(folder))
    def stop(_signum, _frame):
        raise KeyboardInterrupt
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, stop)
    sys.argv = [str(path)]
    runpy.run_path(str(path), run_name="__main__")
    return 0
