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
REQUIRED = ("pyproject.toml", "launcher/fish_launcher/__main__.py")
PACKAGES = ("PyInstaller", "numpy", "onnxruntime", "tokenizers")
API_SHA_FILE = ROOT / "packaging" / "api-source.sha"
BASE_SHA_FILE = ROOT / "packaging" / "base-source.sha"
LAUNCHER_SHA_FILE = ROOT / "packaging" / "launcher-source.sha"
LAUNCHER_RUNTIME_SHA_FILE = ROOT / "packaging" / "launcher-runtime-source.sha"
LAUNCHER_EVIDENCE_SHA_FILE = ROOT / "packaging" / "launcher-evidence-source.sha"
LAUNCHER_RUNTIME_TREE_FILE = ROOT / "packaging" / "launcher-runtime-tree.sha256"
ROOT_FILES = (
    "LICENSE", "PACKAGING.md", "SOURCE_MANIFEST.md",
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


def tree_digest(directory: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in directory.rglob("*")
                       if item.is_file() and item.suffix not in {".pyc", ".pyo"}
                       and "__pycache__" not in item.parts):
        digest.update(path.relative_to(directory).as_posix().encode("utf-8"))
        digest.update(b"\0")
        raw = path.read_bytes()
        if path.suffix in {".py", ".md", ".toml", ".json"}:
            raw = raw.replace(b"\r\n", b"\n")
        digest.update(raw)
    return digest.hexdigest()


def source_pins() -> tuple[str, str, str, str, str, str]:
    base_sha = BASE_SHA_FILE.read_text(encoding="ascii").strip()
    launcher_sha = LAUNCHER_SHA_FILE.read_text(encoding="ascii").strip()
    launcher_runtime_sha = LAUNCHER_RUNTIME_SHA_FILE.read_text(encoding="ascii").strip()
    launcher_evidence_sha = LAUNCHER_EVIDENCE_SHA_FILE.read_text(encoding="ascii").strip()
    api_sha = API_SHA_FILE.read_text(encoding="ascii").strip()
    pins = (base_sha, launcher_sha, launcher_runtime_sha, launcher_evidence_sha, api_sha)
    if any(len(value) != 40 for value in pins):
        raise RuntimeError("packaging source pin files must contain full 40-character commit SHA values")
    expected_pins = (
        "3b99c1b5046663fc446b238fe7a69b8073d8c6db",
        "cb30d4129966a03ecea24de6babb80998ac29b81",
        "0a8a378d181c6af59e1b7899130060ffc32cc799",
        "cb30d4129966a03ecea24de6babb80998ac29b81",
        "9c9d5697feb72cf91596628dd15b15e0988c8957",
    )
    if pins != expected_pins:
        raise RuntimeError(f"source pins do not match the reviewed manifest: {pins!r}")
    if launcher_sha != launcher_evidence_sha:
        raise RuntimeError("launcher pin and evidence pin do not match")
    expected_runtime_tree = LAUNCHER_RUNTIME_TREE_FILE.read_text(encoding="ascii").strip()
    runtime_root = ROOT / "launcher" / "fish_launcher"
    actual_tree = tree_digest(runtime_root)
    print(f"Launcher runtime normalized SHA-256: {actual_tree}; expected: {expected_runtime_tree}", flush=True)
    if actual_tree != expected_runtime_tree:
        print(f"Checkout: {ROOT}; platform: {platform.platform()}", file=sys.stderr)
        attrs = ROOT / ".gitattributes"
        print(attrs.read_text(encoding="utf-8") if attrs.exists() else "No .gitattributes", file=sys.stderr)
        autocrlf = subprocess.run(["git", "config", "--get", "core.autocrlf"], cwd=ROOT,
                                 capture_output=True, text=True, check=False)
        print(f"core.autocrlf={autocrlf.stdout.strip()}", file=sys.stderr)
        for path in sorted(runtime_root.glob("*.py")):
            raw = path.read_bytes()
            print(f"{path.name} bytes={len(raw)} sha256={hashlib.sha256(raw).hexdigest()}", file=sys.stderr)
        raise RuntimeError("vendored launcher runtime code differs from the reviewed runtime tree")
    api_root_text = os.environ.get("FISH_API_SOURCE_ROOT")
    if not api_root_text:
        raise RuntimeError("FISH_API_SOURCE_ROOT must point to the pinned API checkout")
    api_root = Path(api_root_text).expanduser().resolve()
    if not (api_root / "server/server_api.py").is_file():
        raise RuntimeError(f"pinned API checkout is missing server/server_api.py: {api_root}")
    actual_api_sha = subprocess.run(
        ["git", "-C", str(api_root), "rev-parse", "HEAD"], check=True,
        capture_output=True, text=True,
    ).stdout.strip()
    if actual_api_sha != api_sha:
        raise RuntimeError(f"API checkout SHA {actual_api_sha} != pinned {api_sha}")
    expected_api_files = {
        "server/server_api.py": "20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62",
        "server/config.example.json": "91da73b4951e8e5545460adece85881fec75eadd258cfdddf99bd56ab1c28488",
    }
    for relative, expected in expected_api_files.items():
        raw = (api_root / relative).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(raw).hexdigest() != expected:
            raise RuntimeError(f"pinned API source file was modified: {relative}")
    return base_sha, launcher_sha, launcher_runtime_sha, launcher_evidence_sha, api_sha, expected_runtime_tree


def write_checksums(bundle: Path) -> Path:
    rows = []
    for path in sorted(p for p in bundle.rglob("*") if p.is_file() and p.name != "SHA256SUMS"):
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
        (base_sha, launcher_sha, launcher_runtime_sha, launcher_evidence_sha, api_sha,
         launcher_runtime_tree_sha) = source_pins()
    except (OSError, subprocess.CalledProcessError, RuntimeError) as exc:
        print(f"Cannot identify a reproducible source build: {exc}", file=sys.stderr)
        return 2

    bundle_name = f"fish-detector-{sha}-{os_tag}-{arch_tag}"
    spec = ROOT / "packaging" / "native" / "fish_detector.spec"
    env = os.environ.copy()
    env["FISH_PACKAGE_NAME"] = bundle_name
    env["FISH_API_SOURCE_SHA"] = api_sha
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
        source = ROOT / name if name in ("LICENSE", "PACKAGING.md", "SOURCE_MANIFEST.md") else ROOT / "packaging" / "native" / name
        shutil.copy2(source, bundle / name)
    (bundle / "SOURCE_SHA").write_text(sha + "\n", encoding="ascii")
    (bundle / "BASE_SOURCE_SHA").write_text(base_sha + "\n", encoding="ascii")
    (bundle / "API_SOURCE_SHA").write_text(api_sha + "\n", encoding="ascii")
    (bundle / "LAUNCHER_SOURCE_SHA").write_text(launcher_sha + "\n", encoding="ascii")
    (bundle / "LAUNCHER_RUNTIME_SOURCE_SHA").write_text(launcher_runtime_sha + "\n", encoding="ascii")
    (bundle / "LAUNCHER_EVIDENCE_SOURCE_SHA").write_text(launcher_evidence_sha + "\n", encoding="ascii")
    (bundle / "LAUNCHER_RUNTIME_TREE_SHA256").write_text(launcher_runtime_tree_sha + "\n", encoding="ascii")
    (bundle / "SOURCE_MANIFEST.md").write_text(
        "\n".join((
            f"Packaging source SHA: {sha}",
            f"Base source SHA: {base_sha}",
            f"API source SHA: {api_sha}",
            f"Launcher provenance SHA: {launcher_sha}",
            f"Launcher runtime SHA (unchanged in provenance commit): {launcher_runtime_sha}",
            f"Launcher evidence SHA: {launcher_evidence_sha}",
            f"Launcher runtime tree SHA-256: {launcher_runtime_tree_sha}",
            "Launcher provenance commit adds documentation/evidence only; runtime behavior is unchanged from the runtime SHA.",
            "Embedded ONNX model weights are not included.",
            "",
        )), encoding="utf-8")
    if os_tag != "windows":
        for wrapper in bundle.glob("*.sh"):
            wrapper.chmod(wrapper.stat().st_mode | 0o111)
        for wrapper in bundle.glob("*.command"):
            wrapper.chmod(wrapper.stat().st_mode | 0o111)
    print(f"SHA256SUMS: {write_checksums(bundle)}")
    print(f"SOURCE_MANIFEST: {bundle / 'SOURCE_MANIFEST.md'}")
    archive_format = "zip" if os_tag == "windows" else "gztar"
    archive = Path(shutil.make_archive(str(bundle), archive_format, root_dir=bundle.parent, base_dir=bundle.name))
    archive_hash = hashlib.sha256()
    with archive.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            archive_hash.update(chunk)
    archive.with_name(archive.name + ".sha256").write_text(
        f"{archive_hash.hexdigest()}  {archive.name}\n", encoding="ascii")
    print(f"ARCHIVE: {archive}; checksum: {archive.name}.sha256")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
