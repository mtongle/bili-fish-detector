from pathlib import Path
import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent.parent
API_ROOT = ROOT
bundle_name = os.environ.get("FISH_PACKAGE_NAME", "fish-detector")
sys.path.insert(0, str(ROOT / "launcher"))
sys.path.insert(0, str(ROOT / "embedded"))
datas = [
    (str(API_ROOT / "server" / "server_api.py"), "server"),
    (str(API_ROOT / "server" / "config.example.json"), "server"),
    (str(ROOT / "model" / "semantic_lgb.json"), "model"),
    (str(ROOT / "embedded" / "fish_embedded" / "__init__.py"), "embedded/fish_embedded"),
    (str(ROOT / "embedded" / "fish_embedded" / "api.py"), "embedded/fish_embedded"),
    (str(ROOT / "embedded" / "fish_embedded" / "embedder.py"), "embedded/fish_embedded"),
    (str(ROOT / "embedded" / "fish_embedded" / "fetch.py"), "embedded/fish_embedded"),
    (str(ROOT / "embedded" / "fish_embedded" / "trees.py"), "embedded/fish_embedded"),
    (str(ROOT / "embedded" / "fish_embedded" / "assets" / "semantic_lgb.json"), "embedded/fish_embedded/assets"),
    (str(ROOT / "PACKAGING.md"), "docs"),
    (str(ROOT / "launcher" / "README.md"), "docs"),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
]
for wrapper in (
    "start.bat", "stop.bat", "doctor.bat",
    "start.command", "stop.command", "doctor.command",
    "start.sh", "stop.sh", "doctor.sh",
):
    datas.append((str(ROOT / "packaging" / "native" / wrapper), "."))
# Frozen interpreters can ship without a compiled-in CA store. Collect the verified
# certifi bundle so launcher/fish_launcher/trust.py can fall back to it at
# _internal/certifi/cacert.pem without ever disabling certificate verification.
datas += collect_data_files("certifi", includes=["cacert.pem"])
binaries = []
launcher_datas, launcher_binaries, launcher_hiddenimports = collect_all("fish_launcher")
datas += launcher_datas
binaries += launcher_binaries
hiddenimports = ["fish_launcher"] + collect_submodules("fish_launcher") + launcher_hiddenimports
hiddenimports += collect_submodules("fish_embedded")
hiddenimports.append("numpy")
hiddenimports.append("certifi")
# The first-run setup window needs Tcl/Tk collected explicitly, not only transitively.
hiddenimports += ["tkinter", "tkinter.ttk", "tkinter.messagebox"]
for package in ("numpy", "onnxruntime", "tokenizers"):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports

a = Analysis(
    [str(ROOT / "packaging" / "native" / "entrypoint.py")],
    pathex=[str(ROOT), str(ROOT / "launcher"), str(ROOT / "embedded")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [("X utf8", None, "OPTION")],
    exclude_binaries=True,
    name="fish-detector",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=bundle_name,
)
