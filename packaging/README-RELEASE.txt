Astral Atlas — Linux release archive
====================================

This archive contains the self-contained Astral Atlas onedir bundle
(AstralAtlas/), the desktop icons, install.sh and LICENSE. It does not need the
source repository, a virtualenv, Node.js, or root access.

License: the Astral Atlas source code is MIT (see LICENSE). The bundled OCR
model coord_ctc_v1.onnx is GPL-3.0 (IMAO, upstream source link in
THIRD_PARTY_NOTICES.md), and the game marker/tile assets remain copyright Kuro
Games without a license from this project. See LICENSE, ASSETS.md and
THIRD_PARTY_NOTICES.md. This is an unofficial, non-commercial fan project, not
affiliated with Kuro Games.

Install:
    tar -xzf astral-atlas-<versi>-linux-<arch>.tar.gz
    cd astral-atlas-<versi>-linux-<arch>
    ./install.sh

The installer copies the application to ~/.local/opt/astral-atlas, adds the
`astral-atlas` command in ~/.local/bin, installs the menu entry and hicolor
icons under ~/.local/share, and keeps user data (found markers, active chart,
localStorage) in ~/.local/share/astral-atlas across upgrades.

Check the machine after installing:
    astral-atlas --doctor
    astral-atlas --version
    astral-atlas --browser          # fallback if no native WebKitGTK window

Native window requirements (not bundled):
  * WebKitGTK 4.1 + PyGObject (Arch: webkit2gtk-4.1 python-gobject;
    Debian/Ubuntu: gir1.2-webkit2-4.1 python3-gi;
    Fedora: webkit2gtk4.1 python3-gobject)
  * The frozen bundle tries its embedded pywebview, then a system-Python
    WebKitGTK helper; if neither works, use --browser.

Capture requirements (not bundled):
  * Wayland wlroots/Hyprland/Sway: `grim` (and `hyprctl` for monitor/gate)
  * X11: bundled `mss` (live X11 test limited to Xwayland rootful)
  * GNOME/KDE Wayland: opt-in `--backend portal` needs xdg-desktop-portal,
    PipeWire, GStreamer pipewiresrc and system python-dbus/python-gobject.

Uninstall:
    ~/.local/opt/astral-atlas/install.sh --uninstall
    ~/.local/opt/astral-atlas/install.sh --uninstall --purge   # + user data

Options: ./install.sh --help

{{BUILD_INFO}} The bundle contains third-party game marker/tile assets for
non-commercial fan use and a GPL-3.0 OCR model; see ASSETS.md and
THIRD_PARTY_NOTICES.md in this archive. No game memory, injection, or input
automation is used — capture is passive screen capture + OCR.
