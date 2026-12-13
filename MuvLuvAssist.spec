# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building MuvLuvAssist (--onedir Windows GUI bundle)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all

datas = [
    ("src/muvluv_assist/ui/check.svg", "muvluv_assist/ui"),
    ("src/muvluv_assist/ui/chevron_down.svg", "muvluv_assist/ui"),
    ("src/muvluv_assist/ui/chevron_up.svg", "muvluv_assist/ui"),
    ("src/muvluv_assist/data/master_schema.json", "muvluv_assist/data"),
    ("src/muvluv_assist/data/ui_graph_map.json", "muvluv_assist/data"),
    ("mascot.png", "."),
    ("scripts/setup_local_rdp.ps1", "scripts"),
]
for _bridge_dll in (
    Path("bridge_plugin/bin/Release/net6.0/MuvLuvBridge.dll"),
    Path("bridge_plugin/bin/Debug/net6.0/MuvLuvBridge.dll"),
):
    if _bridge_dll.is_file():
        datas.append((str(_bridge_dll), "."))
        break
binaries = []
hiddenimports = []

for pkg in ("rapidocr", "onnxruntime"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

icon_file = "mascot.png" if Path("mascot.png").is_file() else None

a = Analysis(
    ["src/muvluv_assist/ui/app.py"],
    pathex=["src"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MuvLuvAssist",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=icon_file,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="MuvLuvAssist",
)
