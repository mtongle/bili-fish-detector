from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from pathlib import PurePosixPath

_SPEC = importlib.util.spec_from_file_location(
    "verify_archive", Path(__file__).parents[1] / "verify_archive.py")
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MODULE
_SPEC.loader.exec_module(_MODULE)
load_members = _MODULE.load_members
one_bundle_root = _MODULE.one_bundle_root
verify_manifest = _MODULE.verify_manifest
_BUILD_SPEC = importlib.util.spec_from_file_location(
    "native_build", Path(__file__).parents[1] / "build.py")
assert _BUILD_SPEC is not None and _BUILD_SPEC.loader is not None
_BUILD_MODULE = importlib.util.module_from_spec(_BUILD_SPEC)
sys.modules[_BUILD_SPEC.name] = _BUILD_MODULE
_BUILD_SPEC.loader.exec_module(_BUILD_MODULE)


def write_tar(path: Path, rows: list[tuple[str, str, bytes | str | None]]) -> None:
    with tarfile.open(path, mode="w:gz") as archive:
        for name, kind, value in rows:
            item = tarfile.TarInfo(name)
            if kind == "directory":
                item.type = tarfile.DIRTYPE
                archive.addfile(item)
            elif kind == "file":
                raw = value if isinstance(value, bytes) else str(value).encode()
                item.size = len(raw)
                archive.addfile(item, io.BytesIO(raw))
            elif kind == "symlink":
                item.type = tarfile.SYMTYPE
                item.linkname = str(value)
                archive.addfile(item)
            elif kind == "hardlink":
                item.type = tarfile.LNKTYPE
                item.linkname = str(value)
                archive.addfile(item)
            else:
                raise AssertionError(kind)


def make_tar(rows: list[tuple[str, str, bytes | str | None]]) -> dict:
    with tempfile.NamedTemporaryFile(suffix=".tar.gz") as temp:
        write_tar(Path(temp.name), rows)
        temp.seek(0)
        members = load_members(Path(temp.name))
    return members


def file_row(name: str, data: bytes) -> str:
    return f"{hashlib.sha256(data).hexdigest()}  {name}\n"


class TestArchiveLinks(unittest.TestCase):
    def test_manifest_writer_covers_regular_and_file_links_but_not_directory_links(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "bundle"
            (root / "data").mkdir(parents=True)
            target = root / "data/target.bin"
            target.write_bytes(b"payload")
            os.link(target, root / "data/hardlink.bin")
            (root / "data/filelink.bin").symlink_to("target.bin")
            (root / "directory-link").symlink_to("data", target_is_directory=True)
            manifest = _BUILD_MODULE.write_checksums(root)
            rows = {line.split("  ", 1)[1] for line in manifest.read_text().splitlines()}
            self.assertEqual(rows, {"data/target.bin", "data/hardlink.bin", "data/filelink.bin"})

    def test_valid_relative_symlink_hardlink_and_framework_directory_link(self):
        data = b"framework-binary"
        manifest = (file_row("data/file", data)
                    + file_row("data/hardcopy", data)
                    + file_row("data/file-link", data)
                    + file_row("framework/Versions/1.2/Python", data)
                    + file_row("framework/Python", data)).encode()
        members = make_tar([
            ("bundle", "directory", None),
            ("bundle/data", "directory", None),
            ("bundle/data/file", "file", data),
            ("bundle/data/hardcopy", "hardlink", "bundle/data/file"),
            ("bundle/data/file-link", "symlink", "file"),
            ("bundle/framework", "directory", None),
            ("bundle/framework/Versions", "directory", None),
            ("bundle/framework/Versions/Current", "symlink", "1.2"),
            ("bundle/framework/Versions/1.2", "directory", None),
            ("bundle/framework/Versions/1.2/Python", "file", data),
            ("bundle/framework/Python", "hardlink", "bundle/framework/Versions/Current/Python"),
            ("bundle/SHA256SUMS", "file", manifest),
        ])
        root = one_bundle_root(members)
        self.assertEqual(verify_manifest(members, root), 5)

    def test_full_archive_verifies_framework_hardlink_through_current_symlink(self):
        root = "fish-detector-test-macos-arm64"
        repo = Path(__file__).parents[3]
        files = {
            "SOURCE_SHA": "a" * 40 + "\n",
            "API_SOURCE_SHA": "9c9d5697feb72cf91596628dd15b15e0988c8957\n",
            "BASE_SOURCE_SHA": "3b99c1b5046663fc446b238fe7a69b8073d8c6db\n",
            "LAUNCHER_SOURCE_SHA": "8cf1b8031d785ce455827f58b67134f409b70fc0\n",
            "LAUNCHER_EVIDENCE_SOURCE_SHA": "8cf1b8031d785ce455827f58b67134f409b70fc0\n",
            "LAUNCHER_RUNTIME_SOURCE_SHA": "368e1257073dde435a2a21681eb01da6f7921cb6\n",
            "LAUNCHER_RUNTIME_TREE_SHA256": "82a3df0ac9ff40b3f44bdbd16fce2d6a3ee931494d9d15f29e5bbc1923d95358\n",
            "_internal/server/server_api.py": (repo / "server/server_api.py").read_bytes(),
            "_internal/server/config.example.json": (repo / "server/config.example.json").read_bytes(),
            "_internal/Python.framework/Versions/3.12/Python": b"framework-runtime",
        }
        manifest = "".join(file_row(name, data.encode() if isinstance(data, str) else data)
                                for name, data in sorted(files.items()))
        framework_hardlink = "_internal/Python.framework/Python"
        manifest += file_row(framework_hardlink, files["_internal/Python.framework/Versions/3.12/Python"])
        files["SHA256SUMS"] = manifest.encode()
        rows = [(root, "directory", None)]
        directories = {
            str(PurePosixPath(relative).parent)
            for relative in files
        }
        for directory in sorted(directories):
            if directory not in (".", root):
                rows.append((f"{root}/{directory}", "directory", None))
        rows.extend((f"{root}/{name}", "file", data) for name, data in files.items())
        rows.extend([
            (f"{root}/_internal/Python.framework/Versions/Current", "symlink", "3.12"),
            (f"{root}/{framework_hardlink}", "hardlink",
             f"{root}/_internal/Python.framework/Versions/Current/Python"),
        ])
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "bundle.tar.gz"
            write_tar(archive, rows)
            sha = hashlib.sha256(archive.read_bytes()).hexdigest()
            (Path(str(archive) + ".sha256")).write_text(f"{sha}  {archive.name}\n", encoding="ascii")
            digest, count = _MODULE.verify_archive(archive, "a" * 40)
            self.assertEqual(digest, sha)
            self.assertEqual(count, len(files) - 1 + 1)

    def test_rejects_symlink_escape_and_absolute_target(self):
        for target in ("../../../outside", "/outside/file", "C:/outside/file"):
            with self.subTest(target=target):
                members = make_tar([
                    ("bundle", "directory", None),
                    ("bundle/escape", "symlink", target),
                    ("bundle/SHA256SUMS", "file", b"\n"),
                ])
                with self.assertRaisesRegex(ValueError, "target|absolute|drive-qualified"):
                    verify_manifest(members, "bundle")

    def test_rejects_dangling_link_and_cycle(self):
        cases = [
            [("bundle", "directory", None), ("bundle/dangling", "symlink", "missing")],
            [("bundle", "directory", None), ("bundle/a", "symlink", "b"),
             ("bundle/b", "symlink", "a")],
        ]
        for rows in cases:
            with self.subTest(rows=rows):
                members = make_tar(rows + [("bundle/SHA256SUMS", "file", b"\n")])
                with self.assertRaisesRegex(ValueError, "dangling|cyclic"):
                    verify_manifest(members, "bundle")

    def test_rejects_hardlink_escape(self):
        members = make_tar([
            ("bundle", "directory", None),
            ("bundle/data", "directory", None),
            ("bundle/data/link", "hardlink", "../../outside"),
            ("bundle/SHA256SUMS", "file", b"\n"),
        ])
        with self.assertRaisesRegex(ValueError, "escapes bundle root"):
            verify_manifest(members, "bundle")

    def test_requires_manifest_to_cover_all_regular_and_file_link_members(self):
        members = make_tar([
            ("bundle", "directory", None),
            ("bundle/a", "file", b"a"),
            ("bundle/b", "file", b"b"),
            ("bundle/SHA256SUMS", "file", file_row("a", b"a").encode()),
        ])
        with self.assertRaisesRegex(ValueError, "must cover every regular file"):
            verify_manifest(members, "bundle")


if __name__ == "__main__":
    unittest.main()
