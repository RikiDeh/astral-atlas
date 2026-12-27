#!/usr/bin/env python3
"""Minimal WebKitGTK windows used when the bundled pywebview cannot reach ``gi``.

The PyInstaller bundle embeds CPython 3.11 (built in Debian 12 for broad glibc
compatibility). A distro's PyGObject extension is compiled for that distro's
own Python version, so ``import gi`` inside the frozen interpreter only works
when both versions match. When it does not, the desktop shell runs this helper
with the system ``python3`` (which already owns the matching ``gi`` and
WebKitGTK typelibs) and points it at the local UI URL.

The helper owns the main window and, on demand, the compact HUD overlay. The
desktop shell drives the overlay with JSON lines on stdin and reads prefixed
JSON replies on stdout (see ``scripts/run_desktop.py``), so the overlay works
without pywebview: GTK gives frameless/keep-above, ``hyprctl`` still places and
pins it, and click-through uses ``Gdk.Window.set_pass_through``.

It deliberately uses only the standard library plus PyGObject/GTK 3/WebKit2,
because it runs outside the frozen environment. The helper exits when its
parent process exits.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import warnings
from pathlib import Path

PR_SET_PDEATHSIG = 1
#: Prefix for protocol lines on stdout; keeps GTK/WebKit chatter out of it.
PROTOCOL_PREFIX = "@@astral@@"
#: Overlay window defaults, matching ``tracker/overlay.py``.
OVERLAY_WIDTH = 360
OVERLAY_HEIGHT = 400
OVERLAY_TITLE = "Astral Atlas Overlay"
#: JS -> Python message channel used by the overlay's border/resize handles.
MESSAGE_HANDLER = "astral"
#: Smallest overlay the user can resize to.
MIN_OVERLAY_WIDTH = 220
MIN_OVERLAY_HEIGHT = 160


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


def emit(payload: dict) -> None:
    """Write one protocol line to stdout (never raises)."""
    with contextlib.suppress(OSError, ValueError):
        line = json.dumps(payload, separators=(",", ":"))
        sys.stdout.write(f"{PROTOCOL_PREFIX}{line}\n")
        sys.stdout.flush()


def _hyprctl(args: list[str], timeout: float = 1.5) -> str | None:
    """Run ``hyprctl`` when inside a Hyprland session (None otherwise)."""
    binary = shutil.which("hyprctl")
    if not binary or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return None
    try:
        result = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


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


class HelperApp:
    """The main window, the optional overlay and the stdin control channel."""

    def __init__(self, Gdk, GLib, Gtk, WebKit2, context, storage_path: Path) -> None:
        self.Gdk = Gdk
        self.GLib = GLib
        self.Gtk = Gtk
        self.WebKit2 = WebKit2
        self.context = context
        self.storage_path = storage_path
        self.main_window = None
        self.overlay_window = None
        self.overlay_view = None
        self.overlay_manager = None
        self.overlay_title = OVERLAY_TITLE
        self.overlay_address: str | None = None
        self.overlay_x: int | None = None
        self.overlay_y: int | None = None
        self.click_through = False
        self.opacity = 1.0

    # -- Hyprland window geometry -----------------------------------------
    # Wayland ignores client-side window.move()/resize(), so on Hyprland the
    # overlay is moved/resized through its Lua dispatcher API.
    def _hypr_overlay_client(self) -> dict | None:
        raw = _hyprctl(["clients", "-j"])
        if not raw:
            return None
        try:
            clients = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(clients, list):
            return None
        matches = [
            client
            for client in clients
            if isinstance(client, dict) and client.get("title") == self.overlay_title
        ]
        pid = os.getpid()
        own = [client for client in matches if client.get("pid") == pid]
        return (own or matches or [None])[0]

    def _ensure_hypr_overlay(self) -> bool:
        if self.overlay_address and self.overlay_x is not None and self.overlay_y is not None:
            return True
        client = self._hypr_overlay_client()
        if not client:
            return False
        address = client.get("address")
        at = client.get("at")
        if not isinstance(address, str) or not address:
            return False
        self.overlay_address = address
        if isinstance(at, (list, tuple)) and len(at) == 2:
            with contextlib.suppress(TypeError, ValueError):
                self.overlay_x = int(at[0])
                self.overlay_y = int(at[1])
        return True

    def _hypr_dispatch(self, body: str) -> bool:
        if not self._ensure_hypr_overlay() or not self.overlay_address:
            return False
        code = (
            "local w; for _,x in ipairs(hl.get_windows()) do "
            f'if x.address=="{self.overlay_address}" then w=x end end; '
            'if not w then return "missing" end; '
            + body
            + "; return 'ok'"
        )
        raw = _hyprctl(["repl", code])
        return bool(raw and raw.strip() == "ok")

    def _hypr_move_by(self, dx: int, dy: int) -> bool:
        if not self._ensure_hypr_overlay():
            return False
        assert self.overlay_x is not None and self.overlay_y is not None
        x, y = self.overlay_x + int(dx), self.overlay_y + int(dy)
        moved = self._hypr_dispatch(
            f"hl.dispatch(hl.dsp.window.move({{window=w, x={x}, y={y}}}))"
        )
        if moved:
            self.overlay_x, self.overlay_y = x, y
        return moved

    def _hypr_resize(self, width: int, height: int) -> bool:
        if not self._ensure_hypr_overlay():
            return False
        assert self.overlay_x is not None and self.overlay_y is not None
        # Hyprland re-centres a resized window; move it back so the grip keeps
        # the top-left corner in place instead of walking the overlay away.
        body = (
            f"hl.dispatch(hl.dsp.window.resize({{window=w, x={int(width)}, y={int(height)}}})); "
            f"hl.dispatch(hl.dsp.window.move({{window=w, x={self.overlay_x}, y={self.overlay_y}}}))"
        )
        return self._hypr_dispatch(body)

    def _overlay_content_manager(self):
        """User content manager that receives ``astral`` messages from the UI."""
        if self.overlay_manager is not None:
            return self.overlay_manager
        manager = self.WebKit2.UserContentManager()
        with contextlib.suppress(Exception):
            manager.register_script_message_handler(MESSAGE_HANDLER)
            manager.connect(
                f"script-message-received::{MESSAGE_HANDLER}",
                self._on_script_message,
            )
        self.overlay_manager = manager
        return manager

    def _on_script_message(self, _manager, value) -> None:
        """Handle ``{action: move|resize, ...}`` messages sent by the overlay.

        The overlay page's border is the only draggable area, so the window
        moves/resizes only when the user grabs that border. Runs on the GTK
        thread; the message is JSON text.
        """
        window = self.overlay_window
        if window is None:
            return
        try:
            # WebKit delivers a JSCValue; to_string() returns the posted JSON.
            inner = value.get_js_value() if hasattr(value, "get_js_value") else value
            raw = inner.to_string() if hasattr(inner, "to_string") else str(inner)
            payload = json.loads(raw)
        except (ValueError, AttributeError):
            return
        if not isinstance(payload, dict):
            return
        action = payload.get("action")
        try:
            dx = int(payload.get("dx") or 0)
            dy = int(payload.get("dy") or 0)
        except (TypeError, ValueError):
            return
        if action == "move":
            if not self._hypr_move_by(dx, dy):
                x, y = window.get_position()
                window.move(x + dx, y + dy)
        elif action == "resize":
            try:
                min_width = int(payload.get("minWidth") or MIN_OVERLAY_WIDTH)
                min_height = int(payload.get("minHeight") or MIN_OVERLAY_HEIGHT)
            except (TypeError, ValueError):
                min_width, min_height = MIN_OVERLAY_WIDTH, MIN_OVERLAY_HEIGHT
            raw_width = payload.get("width")
            raw_height = payload.get("height")
            if raw_width is not None and raw_height is not None:
                # The page already sends the absolute size; adding dx/dy again
                # would double-count the drag.
                try:
                    new_width = int(raw_width)
                    new_height = int(raw_height)
                except (TypeError, ValueError):
                    return
            else:
                width, height = window.get_size()
                new_width = width + dx
                new_height = height + dy
            self._resize_overlay(
                max(min_width, new_width), max(min_height, new_height)
            )

    def _resize_overlay(self, width: int, height: int) -> bool:
        """Resize the overlay, preferring Hyprland's dispatcher on Wayland."""
        window = self.overlay_window
        if window is None:
            return False
        width = max(MIN_OVERLAY_WIDTH, int(width))
        height = max(MIN_OVERLAY_HEIGHT, int(height))
        resized = False
        with contextlib.suppress(Exception):
            resized = self._hypr_resize(width, height)
        if not resized:
            with contextlib.suppress(Exception):
                # Fallback for X11 and other compositors. GTK's size request
                # grows the window on Wayland when the compositor has no
                # Hyprland-style resize dispatcher.
                window.set_size_request(width, height)
                window.resize(width, height)
        self._emit_overlay_size(width, height)
        return True

    # -- windows -----------------------------------------------------------
    def _webview(self, manager=None):
        if manager is not None:
            # Bind the content manager *and* the app's WebContext: in
            # ``new_with_user_content_manager`` WebKit creates a default
            # context with no persistent storage, so the overlay could not
            # see the main window's localStorage (found marks, active chart).
            try:
                view = self.WebKit2.WebView(
                    user_content_manager=manager, web_context=self.context
                )
            except TypeError:
                view = self.WebKit2.WebView.new_with_user_content_manager(manager)
        else:
            view = self.WebKit2.WebView.new_with_context(self.context)
        # pywebview paints the WebView with the window's background colour so
        # there is no white flash before the page loads; match it here too.
        with contextlib.suppress(Exception):
            rgba = self.Gdk.RGBA()
            rgba.parse("#041013")
            view.set_background_color(rgba)
        settings = view.get_settings()
        for option, value in (
            ("enable_webgl", True),
            ("enable_webaudio", True),
            ("enable_media_stream", True),
            ("javascript_can_access_clipboard", True),
        ):
            with contextlib.suppress(Exception):
                setattr(settings, option, value)
        return view

    def open_main(self, url: str, title: str, width: int, height: int) -> None:
        view = self._webview()
        window = self.Gtk.Window(title=title)
        window.set_default_size(width, height)
        window.set_size_request(980, 640)
        window.set_icon_name("astral-atlas")
        window.add(view)
        window.connect("delete-event", lambda *_args: self.Gtk.main_quit() or False)
        window.connect("destroy", lambda *_args: self.Gtk.main_quit())
        view.load_uri(url)
        window.show_all()
        self.main_window = window

    def start_overlay(self, payload: dict) -> dict:
        if self.overlay_window is not None:
            return {"ok": True, "running": True, "clickThrough": self.click_through}
        url = str(payload.get("url") or "")
        if not url:
            return {"ok": False, "running": False, "error": "url kosong"}
        width = int(payload.get("width") or OVERLAY_WIDTH)
        height = int(payload.get("height") or OVERLAY_HEIGHT)
        x = int(payload.get("x") or 0)
        y = int(payload.get("y") or 0)
        title = str(payload.get("title") or OVERLAY_TITLE)
        view = self._webview(self._overlay_content_manager())
        window = self.Gtk.Window(title=title)
        window.set_decorated(False)
        window.set_resizable(True)
        window.set_keep_above(True)
        window.set_skip_taskbar_hint(True)
        window.set_skip_pager_hint(True)
        window.set_accept_focus(False)
        window.set_focus_on_map(False)
        window.set_default_size(width, height)
        # Minimum only: a size_request equal to the initial size would stop
        # the UI's resize handle from shrinking the overlay.
        window.set_size_request(MIN_OVERLAY_WIDTH, MIN_OVERLAY_HEIGHT)
        window.add(view)
        view.connect("button-press-event", self._begin_drag)
        window.connect("delete-event", self._on_overlay_delete)
        view.load_uri(url)
        window.show_all()
        # Wayland ignores client-side moves; hyprctl places it in that case.
        with contextlib.suppress(Exception):
            window.move(x, y)
        self.overlay_window = window
        self.overlay_view = view
        self.overlay_title = title
        self.overlay_address = None
        self.overlay_x = None
        self.overlay_y = None
        self.click_through = bool(payload.get("clickThrough"))
        applied = self.apply_click_through(self.click_through)
        try:
            self.opacity = max(0.2, min(1.0, float(payload.get("opacity", 1.0))))
        except (TypeError, ValueError):
            self.opacity = 1.0
        if self.opacity < 1.0:
            with contextlib.suppress(Exception):
                window.set_opacity(self.opacity)
        return {
            "ok": True,
            "running": True,
            "clickThrough": self.click_through,
            "passThrough": applied,
            "opacity": self.opacity,
        }

    def stop_overlay(self) -> dict:
        window = self.overlay_window
        self.overlay_window = None
        self.overlay_view = None
        self.overlay_address = None
        self.overlay_x = None
        self.overlay_y = None
        self.click_through = False
        if window is not None:
            with contextlib.suppress(Exception):
                window.destroy()
        return {"ok": True, "running": False, "clickThrough": False}

    def move_overlay(self, payload: dict) -> dict:
        window = self.overlay_window
        if window is None:
            return {"ok": False, "running": False}
        with contextlib.suppress(Exception):
            window.move(int(payload.get("x") or 0), int(payload.get("y") or 0))
        return {"ok": True, "running": True}

    def resize_overlay(self, payload: dict) -> dict:
        window = self.overlay_window
        if window is None:
            return {"ok": False, "running": False}
        try:
            width = max(MIN_OVERLAY_WIDTH, int(payload.get("width") or 0))
            height = max(MIN_OVERLAY_HEIGHT, int(payload.get("height") or 0))
        except (TypeError, ValueError):
            return {"ok": False, "running": True, "error": "ukuran tidak valid"}
        self._resize_overlay(width, height)
        return {"ok": True, "running": True, "width": width, "height": height}

    def _emit_overlay_size(self, width: int | None = None, height: int | None = None) -> None:
        window = self.overlay_window
        if window is None:
            return
        if width is None or height is None:
            width, height = window.get_size()
        emit({"event": "overlay-size", "width": width, "height": height})

    def set_overlay_opacity(self, payload: dict) -> dict:
        window = self.overlay_window
        try:
            value = max(0.2, min(1.0, float(payload.get("opacity", 1.0))))
        except (TypeError, ValueError):
            return {"ok": False, "running": window is not None, "error": "opacity tidak valid"}
        self.opacity = value
        applied = False
        if window is not None:
            try:
                window.set_opacity(value)
                applied = True
            except Exception:  # noqa: BLE001
                applied = False
        return {
            "ok": window is None or applied,
            "running": window is not None,
            "opacity": value,
            "applied": applied,
        }

    def apply_click_through(self, enabled: bool) -> bool:
        self.click_through = bool(enabled)
        window = self.overlay_window
        if window is None:
            return False
        gdk_window = window.get_window()
        if gdk_window is None or not hasattr(gdk_window, "set_pass_through"):
            return False
        try:
            gdk_window.set_pass_through(self.click_through)
        except Exception:  # noqa: BLE001 - compositor may reject the hint
            return False
        return True

    # -- events ------------------------------------------------------------
    def _begin_drag(self, _widget, event) -> bool:
        """Start a native move/resize drag when the press lands on the frame.

        The overlay's page draws a 6 px border and an 18 px bottom-right grip.
        On Wayland moving/resizing through the compositor (``begin_move_drag``
        / ``begin_resize_drag``) is the only reliable route: a client cannot
        position itself, and a page drag using screen coordinates loops when
        the window moves under the pointer. Presses inside the map return
        False so WebKit still pans and zooms it.
        """
        window = self.overlay_window
        if window is None:
            return False
        try:
            x = int(event.x)
            y = int(event.y)
            button = int(event.button)
            x_root = int(event.x_root)
            y_root = int(event.y_root)
            timestamp = int(event.time)
            width, height = window.get_size()
        except (AttributeError, TypeError, ValueError):
            return False
        corner = 22
        edge = 8
        in_resize = x >= width - corner and y >= height - corner
        in_move = x <= edge or y <= edge or x >= width - edge or y >= height - edge
        if self.click_through:
            # Pass-through windows normally receive no input; if the hint was
            # rejected, still offer dragging anywhere.
            with contextlib.suppress(Exception):
                window.begin_move_drag(button, x_root, y_root, timestamp)
            return False
        if in_resize:
            with contextlib.suppress(Exception):
                window.begin_resize_drag(
                    self.Gdk.WindowEdge.SOUTH_EAST,
                    button,
                    x_root,
                    y_root,
                    timestamp,
                )
                return True
            return False
        if in_move:
            with contextlib.suppress(Exception):
                window.begin_move_drag(button, x_root, y_root, timestamp)
                return True
            return False
        # Inside the map: let WebKit pan, zoom and click the mini-map.
        return False

    def _on_overlay_delete(self, *_args) -> bool:
        self.stop_overlay()
        return True

    # -- control channel ---------------------------------------------------
    def listen_stdin(self) -> None:
        threading.Thread(target=self._read_commands, daemon=True).start()

    def _read_commands(self) -> None:
        for raw in sys.stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except ValueError:
                continue
            self.GLib.idle_add(self.handle_command, payload)

    def handle_command(self, payload: object) -> bool:
        if not isinstance(payload, dict):
            return False
        command = payload.get("cmd")
        if command == "overlay-start":
            result = self.start_overlay(payload)
        elif command == "overlay-stop":
            result = self.stop_overlay()
        elif command == "overlay-move":
            result = self.move_overlay(payload)
        elif command == "overlay-resize":
            result = self.resize_overlay(payload)
        elif command == "overlay-opacity":
            result = self.set_overlay_opacity(payload)
        elif command == "overlay-click-through":
            enabled = bool(payload.get("enabled"))
            applied = self.apply_click_through(enabled)
            result = {
                "ok": applied or not enabled,
                "running": self.overlay_window is not None,
                "clickThrough": self.click_through,
                "passThrough": applied,
            }
        elif command == "quit":
            self.Gtk.main_quit()
            result = {"ok": True}
        else:
            result = {"ok": False, "error": f"perintah tidak dikenal: {command}"}
        if "id" in payload:
            result["id"] = payload["id"]
        emit(result)
        return False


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

    try:
        provider = Gtk.CssProvider()
        provider.load_from_data(b"window { background-color: #041013; }")
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
    except Exception:  # noqa: BLE001 - cosmetic only
        pass

    app = HelperApp(Gdk, GLib, Gtk, WebKit2, context, storage_path)
    app.open_main(url, title, width, height)
    app.listen_stdin()
    # The shell waits for this before wiring the overlay control channel.
    emit({"event": "ready"})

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
