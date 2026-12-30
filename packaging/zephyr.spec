# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir specification for Zephyr Linux AppImage builds."""

from pathlib import Path

ROOT_DIR = Path(SPECPATH).resolve().parent
SRC_DIR = ROOT_DIR / "src"
ICON_PATH = SRC_DIR / "zephyr" / "assets" / "io.github.dhruvinkhant333.Zephyr.svg"

a = Analysis(
    [str(SRC_DIR / "zephyr" / "main.py")],
    pathex=[str(SRC_DIR)],
    binaries=[],
    datas=[
        (str(ICON_PATH), "zephyr/assets"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtMultimedia",
        "PySide6.QtQuick",
        "PySide6.QtQml",
        "PySide6.QtCharts",
        "PySide6.QtDesigner",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="zephyr",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="zephyr",
)
