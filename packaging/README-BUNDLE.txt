Astral Atlas - WuWa Live Map (Linux onedir bundle)
===================================================

Run:
    ./AstralAtlas

Useful flags:
    ./AstralAtlas --version
    ./AstralAtlas --doctor        # check session, capture, window and assets
    ./AstralAtlas --browser       # explicit fallback to the system browser
    ./AstralAtlas --headless      # print the UI URL and serve it without a window

The desktop app serves its bundled UI (web/dist) on 127.0.0.1 and opens a
native WebKitGTK window. The tracker child is the same executable invoked with
--run-tracker, so the project virtualenv is not needed at run time.

What is inside:
  web/dist/                          built React/Leaflet UI, tiles, markers, icons
  assets/models/coord_ctc_v1.onnx    tiny OCR model (~1.1 MB)
  assets/appsample_cache/maps/       chart manifests + masks (~124 KB)
  tracker/capture/portal_helper.py   optional portal capture helper (source)
  tracker/window_helper.py           system-Python WebKitGTK window fallback

Not included:
  game map images/caches (assets/maps, assets/appsample_cache/charts)
  RapidOCR fallback (the CTC model is used)

This bundle is built by scripts/build_bundle.py (the Linux release uses a
Debian 12 container for glibc >= 2.36). The exact builder platform, Python
version, glibc and whether it came from the container are recorded in
_internal/build-info.json (release archives also ship MIN_GLIBC).

System dependencies that are NOT bundled:
  * Native window: either WebKitGTK 4.1 + PyGObject for the frozen Python, or
    any system python3 with WebKitGTK 4.1 + PyGObject. The startup path tries
    the embedded pywebview first, then tracker/window_helper.py with the
    system Python. If neither is usable, run with --browser.
      Arch:           webkit2gtk-4.1 python-gobject
      Debian/Ubuntu:  gir1.2-webkit2-4.1 python3-gi
      Fedora:         webkit2gtk4.1 python3-gobject
      openSUSE:       webkit2gtk4.1 python3-gobject-Gtk
  * Wayland/wlroots capture: `grim` (plus `hyprctl` on Hyprland for the
    visible-window check); run `--doctor` for distro-specific hints.
  * Optional portal capture (--backend portal): xdg-desktop-portal (+
    compositor backend), PipeWire, GStreamer pipewiresrc, and system
    python-dbus/python-gobject.
  * X11 fallback: `mss` is bundled; it needs a real X11/Xwayland session.

User data (found markers, active chart, cookies/localStorage) lives in
~/.local/share/astral-atlas and is kept across upgrades. Uninstall the
installed copy with ~/.local/opt/astral-atlas/install.sh --uninstall (add
--purge to remove user data too).

Capture is passive screen capture + OCR only. Game assets remain third-party
property (copyright Kuro Games, non-commercial fan use); the OCR model is
GPL-3.0. See THIRD_PARTY_NOTICES.md / docs/ASSETS.md in the source repository.
