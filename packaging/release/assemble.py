#!/usr/bin/env python3
"""Assemble and verify the v0.1 release asset set from CI artifacts.

Every native archive is verified against its embedded SHA256SUMS and the fixed source SHA;
plugin archives must carry LICENSE and THIRD_PARTY_NOTICES.md. The script writes a
top-level SHA256SUMS plus release-manifest.json and never uploads anything by itself.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERIFY = ROOT / "packaging/native/verify_archive.py"
PLATFORMS = ("windows-x64", "macos-arm64", "macos-x64", "linux-x64")
PLUGIN_REQUIRED = {"LICENSE", "THIRD_PARTY_NOTICES.md"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fail(message: str) -> None:
    print(f"ASSEMBLE ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def verify_native(archive: Path, source_sha: str) -> None:
    subprocess.run([sys.executable, str(VERIFY), str(archive), "--source-sha", source_sha],
                   check=True, cwd=ROOT)


def zip_names(path: Path) -> set[str]:
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.testzip() is not None:
                fail(f"{path} has a corrupt member")
            return set(archive.namelist())
    except zipfile.BadZipFile as exc:
        fail(f"{path} is not a valid ZIP: {exc}")


def check_extension(path: Path) -> None:
    names = zip_names(path)
    missing = ({"manifest.json"} | PLUGIN_REQUIRED) - names
    if missing:
        fail(f"{path.name} is missing {sorted(missing)}")


def check_userscript(path: Path, expected_version: str) -> None:
    text = path.read_text(encoding="utf-8")
    header = text.split("// ==/UserScript==", 1)[0]
    checks = {
        "version": rf"// @version\s+{re.escape(expected_version)}",
        "match": r"// @match\s+https://www\.bilibili\.com/video/\*",
        "connect-v4": r"// @connect\s+127\.0\.0\.1",
        "connect-localhost": r"// @connect\s+localhost",
        "license": r"// @license\s+MIT",
    }
    for label, pattern in checks.items():
        if not re.search(pattern, header):
            fail(f"{path.name} metadata missing {label}")


def check_userscript_zip(path: Path, artifact_name: str) -> None:
    names = zip_names(path)
    missing = ({"LICENSE", "THIRD_PARTY_NOTICES.md", artifact_name}) - names
    if missing:
        fail(f"{path.name} is missing {sorted(missing)}")


def component_versions() -> dict[str, str]:
    manifest = json.loads((ROOT / "browser-extension/src/manifest.json").read_text(encoding="utf-8"))
    userscript = json.loads((ROOT / "userscript/src/metadata.json").read_text(encoding="utf-8"))
    launcher_source = (ROOT / "launcher/fish_launcher/__init__.py").read_text(encoding="utf-8")
    launcher = launcher_source.split('__version__ = "', 1)[1].split('"', 1)[0]
    return {"api": "2.0.0", "launcher": launcher,
            "chrome_extension": manifest["version"], "userscript": userscript["version"],
            "release_tag": "v0.1"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--native-dir", required=True, help="directory with downloaded native artifacts")
    parser.add_argument("--extension-zip", required=True)
    parser.add_argument("--userscript", required=True)
    parser.add_argument("--userscript-zip", required=True)
    parser.add_argument("--source-archive", help="optional git archive of the tagged source")
    parser.add_argument("--out", required=True)
    parser.add_argument("--without-plugins", action="store_true",
                        help="assemble native/Docker-source assets only, for a release without Bilibili plugins")
    parser.add_argument("--allow-partial", action="store_true",
                        help="allow fewer than four native platforms (local pre-CI validation only)")
    args = parser.parse_args()

    source_sha = args.source_sha.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", source_sha):
        fail("--source-sha must be a full 40-character commit SHA")

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    native_dir = Path(args.native_dir).resolve()
    natives = sorted(path for path in native_dir.rglob("*")
                     if path.is_file() and "_internal" not in path.parts
                     and re.match(r"fish-detector-[0-9a-f]{40}-", path.name)
                     and (path.name.endswith(".zip") or path.name.endswith(".tar.gz")))
    if not natives:
        fail(f"no native archives under {native_dir}")
    missing_platforms = [name for name in PLATFORMS if not any(name in path.name for path in natives)]
    if missing_platforms and not args.allow_partial:
        fail(f"missing native platforms: {missing_platforms}")
    if missing_platforms:
        print(f"WARNING: partial native set for local validation: {missing_platforms}")

    assets: list[dict] = []
    for archive in natives:
        print(f"verifying {archive.name}")
        verify_native(archive, source_sha)
        target = out / archive.name
        if archive.resolve() != target:
            shutil.copy2(archive, target)
        sidecar = archive.with_name(archive.name + ".sha256")
        if sidecar.is_file():
            shutil.copy2(sidecar, out / sidecar.name)
        kind = "native"
        platform = next(name for name in PLATFORMS if name in archive.name)
        assets.append({"name": target.name, "kind": kind, "platform": platform,
                       "bytes": target.stat().st_size, "sha256": sha256(target)})

    versions = component_versions()
    if not args.without_plugins:
        extension = Path(args.extension_zip)
        userscript = Path(args.userscript)
        userscript_zip = Path(args.userscript_zip)
        check_extension(extension)
        check_userscript(userscript, versions["userscript"])
        check_userscript_zip(userscript_zip, userscript.name)
        for source, kind in ((extension, "chrome_extension"), (userscript, "userscript"),
                             (userscript_zip, "userscript_zip")):
            target = out / source.name
            shutil.copy2(source, target)
            assets.append({"name": target.name, "kind": kind, "bytes": target.stat().st_size,
                           "sha256": sha256(target)})
    else:
        print("plugin assets intentionally excluded (--without-plugins)")

    if args.source_archive:
        source_archive = Path(args.source_archive)
        if not source_archive.is_file():
            fail(f"source archive not found: {source_archive}")
        target = out / source_archive.name
        shutil.copy2(source_archive, target)
        assets.append({"name": target.name, "kind": "source", "bytes": target.stat().st_size,
                       "sha256": sha256(target)})

    sums = out / "SHA256SUMS"
    lines = [f"{sha256(out / entry['name'])}  {entry['name']}"
             for entry in sorted(assets, key=lambda item: item["name"])]
    sums.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")

    manifest = {"release_tag": versions["release_tag"], "source_sha": source_sha,
                "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "components": versions, "plugins_included": not args.without_plugins,
                "partial": bool(missing_platforms),
                "assets": sorted(assets, key=lambda item: item["name"]),
                "sha256sums": {"name": sums.name, "bytes": sums.stat().st_size,
                               "sha256": sha256(sums)}}
    (out / "release-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(out), "assets": len(assets), "source_sha": source_sha,
                      "plugins_included": not args.without_plugins}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
