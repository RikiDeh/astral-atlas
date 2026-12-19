Astral Atlas - WuWa Live Map (Linux onedir bundle)
===================================================

Run:
    ./AstralAtlas

The desktop app serves its bundled UI (web/dist) on 127.0.0.1 and opens a
native WebKitGTK window. The tracker child is the same executable invoked with
--run-tracker, so no system Python packages from the project venv are needed.

What is inside:
  web/dist/                          built React/Leaflet UI, tiles, markers, icons
  assets/models/coord_ctc_v1.onnx    tiny OCR model (1.1 MB)
  assets/appsample_cache/maps/       chart manifests + masks (~124 KB)
  tracker/capture/portal_helper.py   optional portal capture helper (source)

Not included:
  game map images/caches (assets/maps, assets/appsample_cache/charts)
  RapidOCR fallback (the CTC model is used)

System dependencies that are NOT bundled:
  * Wayland/wlroots capture: `grim` (and `hyprctl` on Hyprland for visibility)
  * WebView window: WebKitGTK 4.1 + PyGObject (gi) available to Python 3.14
  * Optional portal capture: xdg-desktop-portal (+ compositor backend),
    PipeWire, GStreamer pipewiresrc, and system python dbus/PyGObject
  * X11 fallback: `mss` is bundled; it needs a real X11 session

The bundled Python is CPython 3.14 and platform-specific: build on the target
Linux distribution/glibc. Game assets remain third-party property; this bundle
is for personal use. Uninstall by deleting the AstralAtlas folder.
