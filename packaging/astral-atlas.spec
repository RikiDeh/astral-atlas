# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir spec for Astral Atlas (Linux & Windows).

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

import importlib.util
import os
import sys
from pathlib import Path

import webview

ROOT = Path(SPECPATH).resolve().parent
WEBVIEW_ROOT = Path(webview.__file__).resolve().parent
WEBVIEW_JS = WEBVIEW_ROOT / "js"
WEBVIEW_LIB = WEBVIEW_ROOT / "lib"
CONSOLE = os.environ.get("ASTRAL_CONSOLE", "") == "1"

binaries = []
hiddenimports = []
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

if sys.platform.startswith("win"):
    hiddenimports += [
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
        # MssBackend imports mss lazily inside start(), so PyInstaller misses it.
        "mss",
    ]
    # PywebView's WinForms backend loads the WebView2 managed/native DLLs from
    # the ``webview/lib`` folder; embed the whole folder so Edge Chromium works
    # even when WebView2 is not installed system-wide.
    if WEBVIEW_LIB.is_dir():
        datas.append((str(WEBVIEW_LIB), "webview/lib"))
    # BetterCam (DXGI) is optional and imported lazily inside start(); include
    # it only when the build environment has it installed.
    if importlib.util.find_spec("bettercam") is not None:
        from PyInstaller.utils.hooks import collect_all

        bc_datas, bc_binaries, bc_hidden = collect_all("bettercam")
        datas += bc_datas
        binaries += bc_binaries
        hiddenimports += bc_hidden
else:
    hiddenimports += [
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
    binaries=binaries,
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
