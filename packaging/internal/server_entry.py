"""Internal CI-only wrapper; this is not a user-facing launcher."""

from pathlib import Path
import runpy
import sys


if __name__ == "__main__":
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    runpy.run_path(str(root / "server" / "server_api.py"), run_name="__main__")
