#!/usr/bin/env python3
"""Materialize exact pinned API sources into an image, without modifying repository API code."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import urllib.request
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
    parser.add_argument("--source-root", type=Path, help="Use a local fixed API checkout instead of the network")
    args = parser.parse_args()
    actual_pin = (ROOT / "packaging/api-source.sha").read_text(encoding="ascii").strip()
    if actual_pin != API_SHA:
        raise ValueError(f"API pin differs from reviewed file digests: {actual_pin}")
    verified = {}
    for relative, expected in FILES.items():
        if args.source_root:
            raw = (args.source_root / relative).read_bytes()
        else:
            url = f"https://raw.githubusercontent.com/mtongle/bili-fish-detector/{API_SHA}/{relative}"
            with urllib.request.urlopen(url, timeout=60) as response:
                raw = response.read()
        raw = raw.replace(b"\r\n", b"\n")
        digest = hashlib.sha256(raw).hexdigest()
        if digest != expected:
            raise ValueError(f"Pinned API checksum mismatch for {relative}: {digest}")
        target = args.destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        verified[relative] = digest
    pins = {
        name: (ROOT / f"packaging/{name}-source.sha").read_text(encoding="ascii").strip()
        for name in ("base", "api", "launcher", "launcher-runtime", "launcher-evidence")
    }
    pins["packaging"] = os.environ.get("FISH_SOURCE_SHA", "unrecorded-local-build")
    manifest = {"sources": pins, "api_files_sha256": verified,
                "model_weights_included": False,
                "launcher_runtime_behavior": "unchanged from 0a8a378d181c6af59e1b7899130060ffc32cc799"}
    (args.destination / "SOURCE_MANIFEST.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Materialized API {API_SHA} with verified SHA-256 digests; no model download.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
