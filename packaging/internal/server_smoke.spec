from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent.parent
datas = [
    (str(ROOT / "server" / "server_api.py"), "server"),
    (str(ROOT / "server" / "config.example.json"), "server"),
    (str(ROOT / "model" / "semantic_lgb.json"), "model"),
    (str(ROOT / "embedded" / "fish_embedded" / "__init__.py"),
     "embedded/fish_embedded"),
    (str(ROOT / "embedded" / "fish_embedded" / "trees.py"),
     "embedded/fish_embedded"),
]
binaries = []
hiddenimports = ["numpy"]

a = Analysis(
    [str(ROOT / "packaging" / "internal" / "server_entry.py")],
    pathex=[str(ROOT), str(ROOT / "embedded")],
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
    [],
    exclude_binaries=True,
    name="fish-server-internal-smoke",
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
    name="fish-server-internal-smoke",
)
