Astral Atlas - WuWa Live Map (Windows onedir bundle)
====================================================

Run:
    AstralAtlas.exe

Useful flags:
    AstralAtlas.exe --version
    AstralAtlas.exe --doctor        # check session, capture, window and assets
    AstralAtlas.exe --browser       # explicit fallback to the default browser
    AstralAtlas.exe --headless      # print the UI URL and serve it without a window

The desktop app serves its bundled UI (web/dist) on 127.0.0.1 and opens a
native WebView2 window through pywebview. The tracker child is the same
executable invoked with --run-tracker, so no Python install or virtualenv is
needed at run time.

What is inside:
  web/dist/                          built React/Leaflet UI, tiles, markers, icons
  assets/models/coord_ctc_v1.onnx    tiny OCR model (~1.1 MB)
  assets/appsample_cache/maps/       chart manifests + masks (~124 KB)

Not included:
  game map images/caches (assets/maps, assets/appsample_cache/charts)
  RapidOCR fallback (the CTC model is used)

System requirements (not bundled):
  * Windows 10/11 x64.
  * Microsoft Edge WebView2 Runtime (preinstalled on current Windows 10/11;
    otherwise install the free Evergreen Runtime from Microsoft).
  * Capture: DXGI via `bettercam` when included in the bundle, with `mss` as
    the automatic fallback. Both are passive screen capture.
  * Global hotkeys use Win32 Raw Input (RIDEV_INPUTSINK, passive, no admin)
    with RegisterHotKey as fallback. Defaults: Alt+Q quick-mark, Alt+M toggle
    overlay, Alt+C toggle click-through; remappable from the HUD overlay panel
    and saved in %LOCALAPPDATA%\AstralAtlas\settings.json.
  * Overlay placement/pinning and click-through use Win32 window APIs; the app
    is Per-Monitor-V2 DPI aware so multi-monitor and 125%/150% scaling match
    physical pixels.

User data (found markers, active chart, settings, cookies/localStorage) lives
in %LOCALAPPDATA%\AstralAtlas and is kept across upgrades.

Capture is passive screen capture + OCR only: no game memory reading, DLL
injection, or input automation. Game assets remain third-party property
(copyright Kuro Games, non-commercial fan use); the OCR model is GPL-3.0. See
THIRD_PARTY_NOTICES.md / docs/ASSETS.md in the source repository.
