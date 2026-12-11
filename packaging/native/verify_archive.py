#!/usr/bin/env python3
"""Verify a packaged archive sidecar, source identity, and internal file checksums."""

from __future__ import annotations

import argparse
import hashlib
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

API_SHA = "9c9d5697feb72cf91596628dd15b15e0988c8957"


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def archived_files(archive: Path) -> dict[str, bytes]:
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as bundle:
            return {name: bundle.read(name) for name in bundle.namelist() if not name.endswith("/")}
    with tarfile.open(archive, "r:gz") as bundle:
        result = {}
        for item in bundle.getmembers():
            if item.isfile() or item.issym() or item.islnk():
                stream = bundle.extractfile(item)
                if stream is None:
                    continue  # Directory symlinks are not checksum entries.
                result[item.name] = stream.read()
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--source-sha", required=True)
    args = parser.parse_args()
    archive = args.archive.resolve()
    sidecar = archive.with_name(archive.name + ".sha256")
    raw_sidecar = sidecar.read_bytes()
    if b"\r" in raw_sidecar or not raw_sidecar.endswith(b"\n"):
        raise ValueError(f"outer checksum sidecar must use UTF-8/ASCII LF: {sidecar}")
    line = raw_sidecar.decode("ascii").strip()
    expected, filename = line.split("  ", 1)
    if filename != archive.name or digest(archive.read_bytes()) != expected:
        raise ValueError("outer archive SHA-256 verification failed")

    files = archived_files(archive)
    roots = {PurePosixPath(name).parts[0] for name in files if PurePosixPath(name).parts}
    if len(roots) != 1:
        raise ValueError(f"archive must contain one bundle directory, found {sorted(roots)}")
    root = next(iter(roots))
    if any(".venv" in PurePosixPath(name).parts for name in files):
        raise ValueError("workspace virtual environment was included in the archive")

    def content(relative: str) -> bytes:
        return files[f"{root}/{relative}"]

    sums_raw = content("SHA256SUMS")
    if b"\r" in sums_raw or not sums_raw.endswith(b"\n"):
        raise ValueError("bundle SHA256SUMS must be UTF-8/LF without CRLF")
    for row in sums_raw.decode("utf-8").splitlines():
        expected_file, relative = row.split("  ", 1)
        PurePosixPath(relative)
        actual_file = digest(content(relative))
        if actual_file != expected_file:
            raise ValueError(f"bundle SHA-256 mismatch for {relative}: {actual_file} != {expected_file}")
    source_sha = content("SOURCE_SHA").decode("ascii").strip()
    api_sha = content("API_SOURCE_SHA").decode("ascii").strip()
    if source_sha != args.source_sha:
        raise ValueError(f"archive SOURCE_SHA {source_sha} != expected {args.source_sha}")
    if api_sha != API_SHA:
        raise ValueError(f"archive API pin {api_sha} != {API_SHA}")
    for relative, expected_digest in {
        "server/server_api.py": "20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62",
        "server/config.example.json": "91da73b4951e8e5545460adece85881fec75eadd258cfdddf99bd56ab1c28488",
    }.items():
        packaged_path = "_internal/" + relative if f"{root}/_internal/{relative}" in files else relative
        if digest(content(packaged_path).replace(b"\r\n", b"\n")) != expected_digest:
            raise ValueError(f"archive API content differs from reviewed API: {relative}")
    for name, expected_pin in {
        "BASE_SOURCE_SHA": "3b99c1b5046663fc446b238fe7a69b8073d8c6db",
        "LAUNCHER_SOURCE_SHA": "cb30d4129966a03ecea24de6babb80998ac29b81",
        "LAUNCHER_EVIDENCE_SOURCE_SHA": "cb30d4129966a03ecea24de6babb80998ac29b81",
        "LAUNCHER_RUNTIME_SOURCE_SHA": "0a8a378d181c6af59e1b7899130060ffc32cc799",
        "LAUNCHER_RUNTIME_TREE_SHA256": "bdba94aabef17c84cc3d633f2550a5d7d71714cb7a9161256319ff7626482a0a",
    }.items():
        if content(name).decode("ascii").strip() != expected_pin:
            raise ValueError(f"archive source pin differs from reviewed value: {name}")
    print(f"Archive: {archive}")
    print(f"Archive SHA-256: {expected}")
    print(f"SOURCE_SHA: {source_sha}; API_SOURCE_SHA: {api_sha}")
    print(f"Internal SHA256SUMS: PASS ({len(sums_raw.decode('utf-8').splitlines())} files, UTF-8/LF)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
