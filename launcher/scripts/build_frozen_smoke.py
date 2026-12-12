"""Build an isolated one-folder regression package against the fixed API."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from importlib.metadata import distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API_SHA = "9c9d5697feb72cf91596628dd15b15e0988c8957"
API_FILES = {
    "server/server_api.py": "20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62",
    "server/config.example.json": "91da73b4951e8e5545460adece85881fec75eadd258cfdddf99bd56ab1c28488",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New isolated build/evidence directory")
    args = parser.parse_args()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise RuntimeError("Commit launcher changes before building a frozen regression package.")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    source = output / "pinned-api"
    for relative, expected in API_FILES.items():
        raw = subprocess.check_output(["git", "show", f"{API_SHA}:{relative}"], cwd=ROOT)
        if hashlib.sha256(raw).hexdigest() != expected:
            raise RuntimeError(f"Pinned API content mismatch: {relative}")
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    entrypoint = output / "entrypoint.py"
    entrypoint.write_text("from fish_launcher.cli import main\nraise SystemExit(main())\n", encoding="utf-8")
    spec = output / "fish_detector.spec"
    spec.write_text(
        f"ROOT = {str(ROOT)!r}\nAPI_ROOT = {str(source)!r}\nENTRYPOINT = {str(entrypoint)!r}\n" +
        """from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules
ROOT = Path(ROOT)
API_ROOT = Path(API_ROOT)
sys.path[:0] = [str(ROOT / 'launcher'), str(ROOT / 'embedded')]
datas = [(str(API_ROOT / 'server/server_api.py'), 'server'),
         (str(API_ROOT / 'server/config.example.json'), 'server'),
         (str(ROOT / 'model/semantic_lgb.json'), 'model')]
for path in (ROOT / 'embedded/fish_embedded').rglob('*'):
    if path.is_file() and path.suffix in {'.py', '.json'}:
        datas.append((str(path), str(Path('embedded/fish_embedded') / path.relative_to(ROOT / 'embedded/fish_embedded').parent)))
datas += collect_data_files('certifi', includes=['cacert.pem'])
binaries = []
hiddenimports = collect_submodules('fish_launcher') + collect_submodules('fish_embedded')
hiddenimports += ['tkinter', 'tkinter.ttk', 'tkinter.messagebox']
for package in ('numpy', 'onnxruntime', 'tokenizers'):
    package_data, package_binaries, package_imports = collect_all(package)
    datas += package_data
    binaries += package_binaries
    hiddenimports += package_imports
a = Analysis([ENTRYPOINT], pathex=[str(ROOT / 'launcher'), str(ROOT / 'embedded')],
             binaries=binaries, datas=datas, hiddenimports=hiddenimports,
             hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=[], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [('X utf8', None, 'OPTION')], exclude_binaries=True,
          name='fish-detector', debug=False, bootloader_ignore_signals=False, strip=False,
          upx=False, console=True)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='fish-detector')
""", encoding="utf-8")
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
               "--distpath", str(output / "dist"), "--workpath", str(output / "build"), str(spec)]
    result = subprocess.run(command, cwd=ROOT, check=False)
    if result.returncode:
        return result.returncode
    bundle = output / "dist/fish-detector"
    for operation in ("start", "stop", "doctor"):
        wrapper = bundle / f"{operation}.command"
        wrapper.write_text(f'#!/bin/sh\ncd "$(dirname "$0")"\nexec ./fish-detector {operation} "$@"\n')
        wrapper.chmod(0o755)
    identity = {
        "runtime_source_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "api_sha": API_SHA, "api_files": API_FILES, "python": sys.version, "command": command,
        "dependencies": sorted(({"name": dist.metadata["Name"], "version": dist.version}
                                for dist in distributions()), key=lambda row: row["name"].lower()),
    }
    (bundle / "BUILD_IDENTITY.json").write_text(json.dumps(identity, indent=2) + "\n")
    rows = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(bundle).as_posix()}"
            for path in sorted(bundle.rglob("*")) if path.is_file()]
    (bundle / "SHA256SUMS").write_text("\n".join(rows) + "\n")
    print(bundle)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
