#!/usr/bin/env python3
"""Verify the integrated API and record its pinned provenance in an image or bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_SHA = "9c9d5697feb72cf91596628dd15b15e0988c8957"
FILES = {
    "server/server_api.py": "20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62",
    "server/config.example.json": "91da73b4951e8e5545460adece85881fec75eadd258cfdddf99bd56ab1c28488",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, default=ROOT, help="Integrated source tree (defaults to this checkout)")
    args = parser.parse_args()
    actual_pin = (ROOT / "packaging/api-source.sha").read_text(encoding="ascii").strip()
    if actual_pin != API_SHA:
        raise ValueError(f"API pin differs from reviewed file digests: {actual_pin}")
    verified = {}
    for relative, expected in FILES.items():
        raw = (args.source_root / relative).read_bytes()
        raw = raw.replace(b"\r\n", b"\n")
        digest = hashlib.sha256(raw).hexdigest()
        if digest != expected:
            raise ValueError(f"Pinned API checksum mismatch for {relative}: {digest}")
        target = args.destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.resolve() != (args.source_root / relative).resolve():
            target.write_bytes(raw)
        verified[relative] = digest
    pins = {
        name: (ROOT / f"packaging/{name}-source.sha").read_text(encoding="ascii").strip()
        for name in ("base", "api", "launcher", "launcher-runtime", "launcher-evidence")
    }
    pins["packaging"] = os.environ.get("FISH_SOURCE_SHA", "unrecorded-local-build")
    expected_tree = (ROOT / "packaging/launcher-runtime-tree.sha256").read_text(encoding="ascii").strip()
    tree = hashlib.sha256()
    runtime = ROOT / "launcher/fish_launcher"
    for path in sorted(item for item in runtime.rglob("*")
                       if item.is_file() and item.suffix not in {".pyc", ".pyo"}
                       and "__pycache__" not in item.parts):
        tree.update(path.relative_to(runtime).as_posix().encode("utf-8"))
        tree.update(b"\0")
        raw = path.read_bytes()
        if path.suffix in {".py", ".md", ".toml", ".json"}:
            raw = raw.replace(b"\r\n", b"\n")
        tree.update(raw)
    if tree.hexdigest() != expected_tree:
        raise ValueError(f"Launcher runtime tree mismatch: {tree.hexdigest()} != {expected_tree}")
    manifest = {"sources": pins, "api_files_sha256": verified,
                "api_source": "integrated packaging tree/server",
                "launcher_runtime_tree_sha256": expected_tree,
                "model_weights_included": False,
                "launcher_runtime_behavior": "reviewed launcher fix commit: config-conflict fail-closed and API-aligned Ollama tag validation",
                "launcher_runtime_source": "311c09e5183032e27b82266e37932a97b1751e32",
                "launcher_provenance_evidence": "311c09e5183032e27b82266e37932a97b1751e32"}
    (args.destination / "SOURCE_MANIFEST.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"Verified integrated API {API_SHA} and launcher runtime tree; no API/model download.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
