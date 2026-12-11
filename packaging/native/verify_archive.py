#!/usr/bin/env python3
"""Verify archive checksums and safely resolve every bundled link."""

from __future__ import annotations

import argparse
import hashlib
import re
import stat
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

API_SHA = "9c9d5697feb72cf91596628dd15b15e0988c8957"


@dataclass(frozen=True)
class Member:
    kind: str
    data: bytes | None = None
    linkname: str | None = None


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def archive_path(raw: str) -> str:
    if not raw or raw.startswith("/") or "\\" in raw or "\0" in raw:
        raise ValueError(f"unsafe absolute or malformed archive path: {raw!r}")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts or re.match(r"^[A-Za-z]:", parts[0]) or any(part == ".." for part in parts):
        raise ValueError(f"unsafe archive member path: {raw!r}")
    return "/".join(parts)


def safe_link_target(linkname: str, *, kind: str, member_path: str, root: str) -> str:
    if not linkname or linkname.startswith("/") or "\\" in linkname or "\0" in linkname:
        raise ValueError(f"absolute or malformed {kind} target for {member_path}: {linkname!r}")
    components = [component for component in linkname.split("/") if component not in ("", ".")]
    if components and re.match(r"^[A-Za-z]:", components[0]):
        raise ValueError(f"drive-qualified {kind} target for {member_path}: {linkname!r}")
    if kind == "symlink":
        parts = list(PurePosixPath(member_path).parts[:-1])
    else:
        # Tar hard-link names are archive-root-relative, unlike symlink targets.
        parts = []
    # Keep '..' until resolution so a directory symlink is followed before
    # processing the next parent component, matching filesystem semantics.
    parts.extend(components)
    if not parts or parts[0] != root:
        raise ValueError(f"{kind} target escapes bundle root: {member_path} -> {linkname}")
    return "/".join(parts)


def load_members(archive: Path) -> dict[str, Member]:
    members: dict[str, Member] = {}

    def add(raw_name: str, member: Member) -> None:
        name = archive_path(raw_name)
        if name in members:
            raise ValueError(f"duplicate archive member: {name}")
        members[name] = member

    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as bundle:
            for item in bundle.infolist():
                mode = item.external_attr >> 16
                if item.is_dir():
                    add(item.filename, Member("directory"))
                elif stat.S_ISLNK(mode):
                    target = bundle.read(item).decode("utf-8")
                    add(item.filename, Member("symlink", linkname=target))
                else:
                    add(item.filename, Member("file", data=bundle.read(item)))
        return add_implicit_directories(members)

    with tarfile.open(archive, "r:gz") as bundle:
        for item in bundle.getmembers():
            if item.isdir():
                add(item.name, Member("directory"))
            elif item.isfile():
                stream = bundle.extractfile(item)
                if stream is None:
                    raise ValueError(f"cannot read regular archive member {item.name}")
                add(item.name, Member("file", data=stream.read()))
            elif item.issym():
                add(item.name, Member("symlink", linkname=item.linkname))
            elif item.islnk():
                add(item.name, Member("hardlink", linkname=item.linkname))
            else:
                raise ValueError(f"unsupported special tar member: {item.name} ({item.type!r})")
    return add_implicit_directories(members)


def add_implicit_directories(members: dict[str, Member]) -> dict[str, Member]:
    """Record parent directories omitted by some ZIP/tar writers."""
    result = dict(members)
    for name in list(members):
        parts = PurePosixPath(name).parts
        for end in range(1, len(parts)):
            parent = "/".join(parts[:end])
            existing = result.get(parent)
            if existing is None:
                result[parent] = Member("directory")
            elif existing.kind != "directory":
                raise ValueError(f"archive member parent is not a directory: {parent} (child {name})")
    return result


def one_bundle_root(members: dict[str, Member]) -> str:
    roots = {PurePosixPath(name).parts[0] for name in members if PurePosixPath(name).parts}
    if len(roots) != 1:
        raise ValueError(f"archive must contain one bundle directory, found {sorted(roots)}")
    root = next(iter(roots))
    if members.get(root) != Member("directory"):
        raise ValueError(f"archive bundle root is not a directory: {root}")
    return root


def resolve_path(path: str, members: dict[str, Member], root: str, seen: frozenset[str] = frozenset()) -> str:
    if len(seen) > 64:
        raise ValueError(f"archive link chain exceeds 64 entries: {path}")
    parts = list(PurePosixPath(path).parts)
    if not parts or parts[0] != root:
        raise ValueError(f"path is outside bundle root {root}: {path}")
    current: list[str] = []
    index = 0
    while index < len(parts):
        if parts[index] == "..":
            if len(current) <= 1:
                raise ValueError(f"archive link target escapes bundle root: {path}")
            current.pop()
            index += 1
            continue
        current.append(parts[index])
        candidate = "/".join(current)
        member = members.get(candidate)
        if member is None:
            raise ValueError(f"dangling archive path: {candidate}")
        is_last = index == len(parts) - 1
        if member.kind in {"symlink", "hardlink"}:
            if candidate in seen:
                raise ValueError(f"cyclic archive link: {candidate}")
            assert member.linkname is not None
            target = safe_link_target(member.linkname, kind=member.kind, member_path=candidate, root=root)
            resolved = resolve_path(target, members, root, seen | {candidate})
            target_member = members[resolved]
            if member.kind == "hardlink" and target_member.kind != "file":
                raise ValueError(f"hardlink target is not a regular file: {candidate} -> {member.linkname}")
            if is_last:
                return resolved
            if target_member.kind != "directory":
                raise ValueError(f"link parent is not a directory: {candidate}")
            current = list(PurePosixPath(resolved).parts)
        elif not is_last and member.kind != "directory":
            raise ValueError(f"non-directory archive member has children: {candidate}")
        index += 1
    return "/".join(current)


def regular_content(path: str, members: dict[str, Member], root: str) -> bytes:
    resolved = resolve_path(path, members, root)
    member = members[resolved]
    if member.kind != "file" or member.data is None:
        raise ValueError(f"checksum path does not resolve to a regular file: {path}")
    return member.data


def verify_manifest(members: dict[str, Member], root: str) -> int:
    manifest_path = f"{root}/SHA256SUMS"
    resolved_members: dict[str, str] = {}
    for path in members:
        if path != manifest_path:
            resolved_members[path] = resolve_path(path, members, root)
    sums_raw = regular_content(manifest_path, members, root)
    if b"\r" in sums_raw or not sums_raw.endswith(b"\n"):
        raise ValueError("bundle SHA256SUMS must be UTF-8/LF without CRLF")
    rows: dict[str, str] = {}
    for row in sums_raw.decode("utf-8").splitlines():
        try:
            expected, relative = row.split("  ", 1)
        except ValueError as exc:
            raise ValueError(f"malformed SHA256SUMS row: {row!r}") from exc
        safe_relative = archive_path(relative)
        if safe_relative != relative or relative == "SHA256SUMS":
            raise ValueError(f"invalid or recursive checksum path: {relative!r}")
        if relative in rows:
            raise ValueError(f"duplicate SHA256SUMS path: {relative}")
        if len(expected) != 64 or any(character not in "0123456789abcdef" for character in expected):
            raise ValueError(f"invalid SHA-256 digest in manifest: {expected!r}")
        rows[relative] = expected
        actual = digest(regular_content(f"{root}/{relative}", members, root))
        if actual != expected:
            raise ValueError(f"bundle SHA-256 mismatch for {relative}: {actual} != {expected}")

    expected_rows = set()
    for path, member in members.items():
        if path == manifest_path or member.kind == "directory":
            continue
        resolved = resolved_members.get(path) or resolve_path(path, members, root)
        if members[resolved].kind == "file":
            expected_rows.add(path.removeprefix(root + "/"))
    if set(rows) != expected_rows:
        missing = sorted(expected_rows - set(rows))
        extra = sorted(set(rows) - expected_rows)
        raise ValueError(f"SHA256SUMS must cover every regular file and file link (missing={missing[:5]}, extra={extra[:5]})")
    print("SHA256SUMS rule: every regular file and every link resolving to a regular file is listed by content; directory links are validated without content rows.")
    return len(rows)


def verify_archive(archive: Path, expected_source_sha: str) -> tuple[str, int]:
    archive = archive.resolve()
    sidecar = archive.with_name(archive.name + ".sha256")
    raw_sidecar = sidecar.read_bytes()
    if b"\r" in raw_sidecar or not raw_sidecar.endswith(b"\n"):
        raise ValueError(f"outer checksum sidecar must use UTF-8/ASCII LF: {sidecar}")
    try:
        outer_digest, filename = raw_sidecar.decode("ascii").strip().split("  ", 1)
    except ValueError as exc:
        raise ValueError("malformed outer archive checksum sidecar") from exc
    if filename != archive.name or digest(archive.read_bytes()) != outer_digest:
        raise ValueError("outer archive SHA-256 verification failed")

    members = load_members(archive)
    root = one_bundle_root(members)
    for path in members:
        if ".venv" in PurePosixPath(path).parts:
            raise ValueError("workspace virtual environment was included in the archive")
    checksum_count = verify_manifest(members, root)

    def content(relative: str) -> bytes:
        return regular_content(f"{root}/{relative}", members, root)

    source_sha = content("SOURCE_SHA").decode("ascii").strip()
    api_sha = content("API_SOURCE_SHA").decode("ascii").strip()
    if source_sha != expected_source_sha:
        raise ValueError(f"archive SOURCE_SHA {source_sha} != expected {expected_source_sha}")
    if api_sha != API_SHA:
        raise ValueError(f"archive API pin {api_sha} != {API_SHA}")
    for relative, expected_file_digest in {
        "server/server_api.py": "20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62",
        "server/config.example.json": "91da73b4951e8e5545460adece85881fec75eadd258cfdddf99bd56ab1c28488",
    }.items():
        packaged_path = "_internal/" + relative if f"{root}/_internal/{relative}" in members else relative
        if digest(content(packaged_path).replace(b"\r\n", b"\n")) != expected_file_digest:
            raise ValueError(f"archive API content differs from reviewed API: {relative}")
    for name, expected_pin in {
        "BASE_SOURCE_SHA": "3b99c1b5046663fc446b238fe7a69b8073d8c6db",
        "LAUNCHER_SOURCE_SHA": "112ddc1fa6670209b9c9465b6e0cd7e1488e4c4b",
        "LAUNCHER_EVIDENCE_SOURCE_SHA": "112ddc1fa6670209b9c9465b6e0cd7e1488e4c4b",
        "LAUNCHER_RUNTIME_SOURCE_SHA": "112ddc1fa6670209b9c9465b6e0cd7e1488e4c4b",
        "LAUNCHER_RUNTIME_TREE_SHA256": "1b875e2b31f53a07013f14128c8d9084255e7c1f535d8225495efc3d507f49b2",
    }.items():
        if content(name).decode("ascii").strip() != expected_pin:
            raise ValueError(f"archive source pin differs from reviewed value: {name}")
    return outer_digest, checksum_count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--source-sha", required=True)
    args = parser.parse_args()
    archive = args.archive.resolve()
    outer_digest, checksum_count = verify_archive(archive, args.source_sha)
    print(f"Archive: {archive}")
    print(f"Archive SHA-256: {outer_digest}")
    print(f"SOURCE_SHA: {args.source_sha}; API_SOURCE_SHA: {API_SHA}")
    print(f"Internal SHA256SUMS: PASS ({checksum_count} entries, UTF-8/LF; regular files and file links fully covered)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
