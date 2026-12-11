#!/usr/bin/env python3
"""Build the user-facing one-folder package after fish_launcher lands."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = ("pyproject.toml", "fish_launcher/__main__.py")
PACKAGES = ("PyInstaller", "numpy", "onnxruntime", "tokenizers")
ROOT_FILES = (
    "LICENSE", "PACKAGING.md",
    "start.bat", "stop.bat", "doctor.bat",
    "start.command", "stop.command", "doctor.command",
    "start.sh", "stop.sh", "doctor.sh",
)


def source_identity() -> tuple[str, str, str]:
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
        capture_output=True, text=True,
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "status", "--porcelain"], cwd=ROOT, check=True,
        capture_output=True, text=True,
    ).stdout.strip()
    if dirty:
        raise RuntimeError("refusing to package a dirty worktree; build from a committed source SHA")

    system = platform.system().lower()
    machine = platform.machine().lower()
    os_tag = {"windows": "windows", "darwin": "macos", "linux": "linux"}.get(system)
    arch_tag = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
    if os_tag is None or arch_tag is None:
        raise RuntimeError(f"unsupported build platform: {system}-{machine}")
    return sha, os_tag, arch_tag


def write_checksums(bundle: Path) -> Path:
    rows = []
    for path in sorted(p for p in bundle.rglob("*") if p.is_file()):
        hasher = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                hasher.update(chunk)
        rows.append(f"{hasher.hexdigest()}  {path.relative_to(bundle).as_posix()}")
    manifest = bundle / "SHA256SUMS"
    manifest.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    missing = [name for name in REQUIRED if not (ROOT / name).exists()]
    if missing:
        print(
            "BLOCKED-ON-LAUNCHER: final native package requires the shared launcher and "
            f"root project metadata; missing: {', '.join(missing)}",
            file=sys.stderr,
        )
        return 2

    absent = [name for name in PACKAGES if importlib.util.find_spec(name) is None]
    if absent:
        print(
            f"Install build dependencies first: {', '.join(absent)}",
            file=sys.stderr,
        )
        return 2

    try:
        sha, os_tag, arch_tag = source_identity()
    except (OSError, subprocess.CalledProcessError, RuntimeError) as exc:
        print(f"Cannot identify a reproducible source build: {exc}", file=sys.stderr)
        return 2

    bundle_name = f"fish-detector-{sha}-{os_tag}-{arch_tag}"
    spec = ROOT / "packaging" / "native" / "fish_detector.spec"
    env = os.environ.copy()
    env["FISH_PACKAGE_NAME"] = bundle_name
    result = subprocess.run(
        [
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
            "--distpath", str(ROOT / "dist"),
            "--workpath", str(ROOT / "build" / "pyinstaller"),
            str(spec),
        ],
        cwd=ROOT,
        env=env,
        check=False,
    )
    if result.returncode:
        return result.returncode

    bundle = ROOT / "dist" / bundle_name
    if not bundle.is_dir():
        print(f"PyInstaller did not create expected bundle: {bundle}", file=sys.stderr)
        return 1
    for name in ROOT_FILES:
        source = ROOT / "packaging" / "native" / name if name not in ("LICENSE", "PACKAGING.md") else ROOT / name
        shutil.copy2(source, bundle / name)
    (bundle / "SOURCE_SHA").write_text(sha + "\n", encoding="ascii")
    if os_tag != "windows":
        for wrapper in bundle.glob("*.sh"):
            wrapper.chmod(wrapper.stat().st_mode | 0o111)
        for wrapper in bundle.glob("*.command"):
            wrapper.chmod(wrapper.stat().st_mode | 0o111)
    print(f"SHA256SUMS: {write_checksums(bundle)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
