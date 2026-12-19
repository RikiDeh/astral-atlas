#!/usr/bin/env python3
"""Minimal WebKitGTK window used when the bundled pywebview cannot reach ``gi``.

The PyInstaller bundle embeds CPython 3.11 (built in Debian 12 for broad glibc
compatibility). A distro's PyGObject extension is compiled for that distro's
own Python version, so ``import gi`` inside the frozen interpreter only works
when both versions match. When it does not, the desktop shell runs this helper
with the system ``python3`` (which already owns the matching ``gi`` and
WebKitGTK typelibs) and points it at the local UI URL.

It deliberately uses only the standard library plus PyGObject/GTK 3/WebKit2,
because it runs outside the frozen environment. Only the main window is
supported; the optional overlay needs pywebview and stays unavailable in this
mode. The helper exits when its parent process exits.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import os
import signal
import sys
import warnings
from pathlib import Path

PR_SET_PDEATHSIG = 1


def load_webkit() -> tuple[object, object, object, object]:
    """Import Gtk 3 / WebKit2 4.1 (falling back to 4.0)."""
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    try:
        gi.require_version("WebKit2", "4.1")
    except ValueError:
        gi.require_version("WebKit2", "4.0")
    from gi.repository import Gdk, GLib, Gtk, WebKit2

    return Gdk, GLib, Gtk, WebKit2


def webkit_version(WebKit2: object) -> str:
    return (
        f"{WebKit2.get_major_version()}."  # type: ignore[attr-defined]
        f"{WebKit2.get_minor_version()}."  # type: ignore[attr-defined]
        f"{WebKit2.get_micro_version()}"  # type: ignore[attr-defined]
    )


def check() -> int:
    try:
        _Gdk, _GLib, _Gtk, WebKit2 = load_webkit()
    except Exception as exc:  # noqa: BLE001 - reported to the caller
        print(f"WebKitGTK/PyGObject tidak tersedia: {exc}", file=sys.stderr)
        return 1
    print(f"WebKitGTK {webkit_version(WebKit2)}")
    return 0


def _die_with_parent() -> None:
    """Ask Linux to terminate this helper if the desktop process dies."""
    if not sys.platform.startswith("linux"):
        return
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
    except Exception:  # noqa: BLE001 - best effort only
        return
    # Parent may have exited between fork and prctl.
    if os.getppid() == 1:
        raise SystemExit(0)


def _storage_dir(path: str | None) -> Path:
    if path:
        return Path(path).expanduser()
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "astral-atlas"


def run(url: str, storage: str | None, title: str, width: int, height: int) -> int:
    _die_with_parent()
    Gdk, GLib, Gtk, WebKit2 = load_webkit()
    GLib.set_prgname("AstralAtlas")
    GLib.set_application_name("Astral Atlas")

    storage_path = _storage_dir(storage)
    storage_path.mkdir(parents=True, exist_ok=True)

    def subdir(name: str) -> str:
        target = storage_path / name
        target.mkdir(parents=True, exist_ok=True)
        return str(target)

    manager = WebKit2.WebsiteDataManager(
        base_data_directory=str(storage_path),
        base_cache_directory=subdir("cache"),
        local_storage_directory=subdir("localstorage"),
        indexeddb_directory=subdir("indexeddb"),
        websql_directory=subdir("websql"),
        hsts_cache_directory=subdir("hsts"),
        itp_directory=subdir("itp"),
        service_worker_registrations_directory=subdir("serviceworkers"),
        dom_cache_directory=subdir("domcache"),
    )
    context = WebKit2.WebContext.new_with_website_data_manager(manager)
    with contextlib.suppress(Exception):
        context.get_cookie_manager().set_persistent_storage(
            str(storage_path / "cookies"), WebKit2.CookiePersistentStorage.TEXT
        )

    view = WebKit2.WebView.new_with_context(context)
    settings = view.get_settings()
    for option, value in (
        ("enable_webgl", True),
        ("enable_webaudio", True),
        ("enable_media_stream", True),
        ("javascript_can_access_clipboard", True),
    ):
        with contextlib.suppress(Exception):
            setattr(settings, option, value)

    try:
        provider = Gtk.CssProvider()
        provider.load_from_data(b"window { background-color: #041013; }")
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
    except Exception:  # noqa: BLE001 - cosmetic only
        pass

    window = Gtk.Window(title=title)
    window.set_default_size(width, height)
    window.set_size_request(980, 640)
    window.set_icon_name("astral-atlas")
    window.add(view)
    window.connect("delete-event", lambda *_args: Gtk.main_quit() or False)
    window.connect("destroy", lambda *_args: Gtk.main_quit())
    view.load_uri(url)
    window.show_all()

    def quit_main(*_args: object) -> bool:
        Gtk.main_quit()
        return False

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        for signum in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, quit_main)
    with contextlib.suppress(KeyboardInterrupt):
        Gtk.main()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="print the WebKitGTK version and exit")
    parser.add_argument("--url", default="", help="local UI URL to load")
    parser.add_argument("--storage", default=None, help="persistent WebKit data directory")
    parser.add_argument("--title", default="Astral Atlas", help="window title")
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--height", type=int, default=900)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.check:
        return check()
    if not args.url:
        print("error: --url diperlukan", file=sys.stderr)
        return 2
    return run(args.url, args.storage, args.title, args.width, args.height)


if __name__ == "__main__":
    raise SystemExit(main())
