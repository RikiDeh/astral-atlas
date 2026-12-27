# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir spec for Astral Atlas (Linux).

Build through ``scripts/build_bundle.py``: it builds the web UI, runs this
spec, copies ``web/dist`` into the bundle, and smoke-tests the result.
Only the small runtime assets are embedded here:

* ``assets/models/coord_ctc_v1.onnx`` (1.1 MB OCR model)
* ``assets/appsample_cache/maps`` (~124 KB chart masks/manifests)
* the portal helper scripts (run by the system Python, not the bundle)
* pywebview's JS bridge

The large ``web/dist`` bundle is copied after PyInstaller finishes so
PyInstaller does not traverse thousands of tile files. Game maps/caches are
never shipped.
"""

import os
from pathlib import Path

import webview

ROOT = Path(SPECPATH).resolve().parent
WEBVIEW_JS = Path(webview.__file__).resolve().parent / "js"
CONSOLE = os.environ.get("ASTRAL_CONSOLE", "") == "1"

datas = [
    (str(ROOT / "assets" / "models" / "coord_ctc_v1.onnx"), "assets/models"),
    (str(ROOT / "assets" / "appsample_cache" / "maps"), "assets/appsample_cache/maps"),
    # PortalBackend runs these with the system Python that has dbus/GStreamer.
    (str(ROOT / "tracker" / "capture" / "portal_helper.py"), "tracker/capture"),
    (str(ROOT / "tracker" / "capture" / "portal_protocol.py"), "tracker/capture"),
    # The optional WebKitGTK window helper is also run by the system Python.
    (str(ROOT / "tracker" / "window_helper.py"), "tracker"),
    (str(WEBVIEW_JS), "webview/js"),
]

hiddenimports = [
    "webview.platforms.gtk",
    # MssBackend imports mss lazily inside start(), so PyInstaller misses it.
    "mss",
    # Portal hotkeys import jeepney lazily inside start().
    "jeepney",
    "jeepney.io.blocking",
]

# The bundle ships the 1 MB CTC model, so the general-purpose RapidOCR
# fallback (and unrelated scientific stacks) are left out to keep it lean.
excludes = [
    "rapidocr_onnxruntime",
    "rapidocr",
    "matplotlib",
    "pandas",
    "scipy",
    "tkinter",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
]

a = Analysis(
    [str(ROOT / "packaging" / "astral_atlas.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AstralAtlas",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=CONSOLE,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="AstralAtlas",
)
