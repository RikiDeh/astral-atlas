"""Desktop app shell: the map UI in a native window, no browser needed.

Serves the built web UI (``web/dist``) plus the loopback tracker-control API
over a private ``127.0.0.1`` HTTP server, then opens a native WebView window
(pywebview: WebKitGTK on Linux, WebView2 on Windows, WKWebView on macOS).

Because the UI is served from ``http://127.0.0.1:<port>`` the WebSocket to the
tracker (``ws://127.0.0.1:8765``) and the control API share one origin, so the
browser-only Vite plugin is not needed at runtime.

Usage:
    python scripts/run_desktop.py                # build check + open the app
    python scripts/run_desktop.py --port 0       # any free port
    python scripts/run_desktop.py --dev http://127.0.0.1:5173
"""

from __future__ import annotations

import argparse
import contextlib
import http.server
import json
import os
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker import __version__  # noqa: E402
from tracker import overlay as overlay_helpers  # noqa: E402
from tracker.control import DEFAULT_PORT, TrackerControl  # noqa: E402
from tracker.doctor import (  # noqa: E402
    ensure_webkit_available,
    find_webkit_python,
    package_hint,
    run_doctor,
)
from tracker.paths import bundle_root, system_env  # noqa: E402

DIST = bundle_root() / "web" / "dist"
APP_NAME = "Astral Atlas · WuWa Live"
APP_TITLE = "Astral Atlas"


#: Preferred UI port. A stable origin keeps ``localStorage`` (found marks, the
#: active chart, dot offsets) between launches; the OS picks another port if
#: this one is taken, so the app still starts when two copies run.
DEFAULT_UI_PORT = 17500


def find_free_port(preferred: int = 0) -> int:
    """Return a free loopback TCP port, preferring ``preferred`` when given."""
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", candidate))
            except OSError:
                continue
            return int(sock.getsockname()[1])
    raise OSError("no free loopback port available")


def is_loopback(address: str | None) -> bool:
    return address in ("127.0.0.1", "::1", "::ffff:127.0.0.1", None)


class AppServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """Static file server for ``web/dist`` with the control API attached."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        *,
        root: Path,
        control: TrackerControl,
        tracker_port: int,
        overlay: OverlayController | None = None,
    ) -> None:
        self.root = root
        self.control = control
        self.tracker_port = tracker_port
        self.overlay = overlay
        super().__init__(address, AppHandler)


class AppHandler(http.server.SimpleHTTPRequestHandler):
    server: AppServer

    # -- helpers -----------------------------------------------------------
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep the desktop console quiet; the UI shows tracker logs itself.
        return

    def translate_path(self, path: str) -> str:
        """Serve files from ``server.root`` regardless of the process cwd."""
        relative = urlparse(path).path.lstrip("/")
        candidate = (self.server.root / relative).resolve()
        root = self.server.root.resolve()
        if candidate != root and root not in candidate.parents:
            return str(root / "index.html")
        if candidate.is_dir():
            candidate = candidate / "index.html"
        return str(candidate)

    def _json(self, status: int, body: dict[str, Any]) -> None:
        payload = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        try:
            host = urlparse(origin).hostname
        except ValueError:
            return False
        return host in ("127.0.0.1", "localhost", "::1")

    def _handle_api(self, route: str, method: str) -> bool:
        if not route.startswith("/api/tracker") and not route.startswith("/api/overlay"):
            return False
        if not is_loopback(self.client_address[0]):
            self._json(403, {"error": "control API hanya untuk localhost"})
            return True
        if route.startswith("/api/overlay"):
            return self._handle_overlay_api(route, method)
        control = self.server.control
        tail = route[len("/api/tracker") :] or "/status"
        if tail == "/status" and method == "GET":
            self._json(200, control.status())
            return True
        if tail in ("/start", "/stop", "/picker") and method == "POST":
            if not self._origin_ok():
                self._json(403, {"error": "origin tidak diizinkan"})
                return True
            if tail == "/start":
                current = control.status()
                if current["running"]:
                    self._json(409, {**current, "error": "tracker sudah berjalan"})
                    return True
                result = control.start()
                self._json(202 if result.get("ok") else 500, result)
                return True
            if tail == "/stop":
                self._json(202, control.stop())
                return True
            # /picker: the portal dialog is drawn by the compositor, not the app.
            from tracker.control import move_share_picker

            result = move_share_picker()
            self._json(200 if result.get("ok") else 404, result)
            return True
        self._json(404, {"error": "endpoint tidak dikenal"})
        return True

    def _handle_overlay_api(self, route: str, method: str) -> bool:
        overlay = self.server.overlay
        tail = route[len("/api/overlay") :] or "/status"
        if overlay is None:
            self._json(200, {"available": False, "running": False, "clickThrough": False, "error": None})
            return True
        if tail == "/status" and method == "GET":
            self._json(200, overlay.status())
            return True
        if tail in ("/start", "/stop", "/click-through") and method == "POST":
            if not self._origin_ok():
                self._json(403, {"error": "origin tidak diizinkan"})
                return True
            body = self._read_json_body()
            if tail == "/start":
                result = overlay.start(click_through=body.get("clickThrough"))
                self._json(200 if result.get("ok") else 500, result)
                return True
            if tail == "/stop":
                self._json(200, overlay.stop())
                return True
            if "clickThrough" not in body:
                self._json(400, {"error": "clickThrough (boolean) diperlukan"})
                return True
            result = overlay.set_click_through(bool(body.get("clickThrough")))
            self._json(200 if result.get("ok") else 500, result)
            return True
        self._json(404, {"error": "endpoint tidak dikenal"})
        return True

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 4096:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    # -- HTTP verbs --------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        route = urlparse(self.path).path
        if self._handle_api(route, "GET"):
            return
        if route == "/app-config.json":
            self._json(200, {"trackerPort": self.server.tracker_port})
            return
        if route == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802 - stdlib naming
        route = urlparse(self.path).path
        if self._handle_api(route, "POST"):
            return
        self._json(404, {"error": "endpoint tidak dikenal"})

    def end_headers(self) -> None:
        # The bundle is content-hashed except index.html; never cache the shell.
        if self.path.endswith(".html") or self.path == "/":
            self.send_header("Cache-Control", "no-store")
        super().end_headers()


def serve(
    root: Path,
    control: TrackerControl,
    tracker_port: int,
    ui_port: int = 0,
    overlay: OverlayController | None = None,
) -> tuple[AppServer, threading.Thread]:
    server = AppServer(
        ("127.0.0.1", ui_port),
        root=root,
        control=control,
        tracker_port=tracker_port,
        overlay=overlay,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def wait_for_server(url: str, timeout: float = 10.0) -> bool:
    deadline = threading.Event()
    waited = 0.0
    while waited < timeout:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as response:
                if response.status < 500:
                    return True
        except OSError:
            pass
        deadline.wait(0.1)
        waited += 0.1
    return False


def default_storage_path() -> Path:
    """Where the webview keeps cookies/localStorage between launches."""
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "AstralAtlas"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "AstralAtlas"
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "astral-atlas"


def notify_failure(summary: str, body: str) -> None:
    """Best-effort desktop notification when launched without a terminal.

    From a menu launcher stderr is invisible, so a missing WebKitGTK would look
    like nothing happened. Never raises; silently does nothing without
    ``notify-send``.
    """
    binary = shutil.which("notify-send")
    if not binary:
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            [binary, "--app-name=Astral Atlas", summary, body],
            env=system_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )


def open_in_browser(url: str) -> bool:
    """Open ``url`` in the system browser without the bundle's library path.

    ``webbrowser`` launches ``xdg-open`` with an inherited environment, which
    in a frozen bundle means the bundled ``LD_LIBRARY_PATH`` and a broken
    ``/bin/sh``. Try a clean ``xdg-open`` first, then fall back to ``webbrowser``.
    """
    opener = shutil.which("xdg-open")
    if opener:
        try:
            result = subprocess.run(
                [opener, url],
                env=system_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            result = None
        if result is not None and result.returncode == 0:
            return True
    try:
        return bool(webbrowser.open(url))
    except Exception:  # noqa: BLE001 - best effort browser launch
        return False


def browser_mode(
    url: str,
    control: TrackerControl,
    server: AppServer | None = None,
) -> int:
    """Serve the UI and open it in the system browser until Ctrl+C/SIGTERM.

    This is the fallback for Linux desktops without usable WebKitGTK/PyGObject
    bindings. The server stays alive while the browser is open; stopping the
    process shuts the tracker down cleanly.
    """
    stop = threading.Event()
    previous: dict[int, Any] = {}
    if threading.current_thread() is threading.main_thread():
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous[signum] = signal.getsignal(signum)
            signal.signal(signum, lambda *_args: stop.set())
    try:
        print(f"UI dibuka di browser: {url}", flush=True)
        print("Tekan Ctrl+C untuk menghentikan Astral Atlas.", flush=True)
        opened = open_in_browser(url)
        if not opened:
            print("Buka URL di atas secara manual di browser.", flush=True)
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        if threading.current_thread() is threading.main_thread():
            for signum, handler in previous.items():
                signal.signal(signum, handler)
        control.shutdown()
        if server is not None:
            with contextlib.suppress(Exception):
                server.shutdown()
    return 0


def window_helper_command(
    python: str,
    script: Path,
    url: str,
    *,
    storage: Path | None = None,
    title: str = APP_TITLE,
    width: int = 1440,
    height: int = 900,
) -> list[str]:
    """Argv for the system-Python WebKitGTK window helper."""
    path = storage if storage is not None else default_storage_path()
    return [
        python,
        str(script),
        "--url",
        url,
        "--storage",
        str(path),
        "--title",
        title,
        "--width",
        str(width),
        "--height",
        str(height),
    ]


def run_window_helper(
    command: list[str],
    control: TrackerControl,
    overlay: OverlayController,
    server: AppServer | None = None,
) -> int:
    """Run the helper window process and clean up when it closes."""
    try:
        process = subprocess.Popen(command, env=system_env())
    except OSError as exc:
        print(f"error: gagal membuka jendela helper WebKitGTK: {exc}", file=sys.stderr)
        control.shutdown()
        if server is not None:
            with contextlib.suppress(Exception):
                server.shutdown()
        return 1
    try:
        code = process.wait()
    except KeyboardInterrupt:
        process.terminate()
        try:
            code = process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            code = 0
    finally:
        overlay.stop()
        control.shutdown()
        if server is not None:
            with contextlib.suppress(Exception):
                server.shutdown()
    if code not in (0, None):
        print(f"error: jendela helper WebKitGTK keluar dengan kode {code}", file=sys.stderr)
        return 1
    return 0


def overlay_url(url: str) -> str:
    """Append ``overlay=1`` to the app URL so the UI renders the compact HUD."""
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}overlay=1"


class OverlayController:
    """Optional always-on-top HUD window with click-through mode.

    The overlay is a second frameless pywebview window pointing at the same
    local UI with ``?overlay=1``. It never touches the game window: it only
    positions itself on the monitor showing the game, pins itself on Hyprland
    (best effort) and can pass pointer input through to the game.

    Creation is deferred until the desktop shell is running; before that
    ``available`` is False and the control API reports it as unsupported.
    """

    def __init__(
        self,
        *,
        url: str = "",
        title: str = overlay_helpers.OVERLAY_TITLE,
        width: int = overlay_helpers.OVERLAY_WIDTH,
        height: int = overlay_helpers.OVERLAY_HEIGHT,
        monitor: str | None = None,
        click_through: bool = False,
        screens_provider: Callable[[], list[Any]] | None = None,
        window_factory: Callable[..., Any] | None = None,
        pin: Callable[[str], bool] | None = None,
        place: Callable[..., bool] | None = None,
        pass_through: Callable[[Any, bool], bool] | None = None,
        settle_seconds: float = 2.5,
    ) -> None:
        self.url = url
        self.title = title
        self.width = width
        self.height = height
        self.monitor = monitor
        self.click_through = bool(click_through)
        self.settle_seconds = settle_seconds
        self._screens_provider = screens_provider
        self._window_factory = window_factory
        self._pin = pin or overlay_helpers.pin_on_hyprland
        self._place = place or overlay_helpers.place_on_hyprland
        self._pass_through = pass_through or overlay_helpers.pass_through
        self._window: Any | None = None
        self._error: str | None = None
        self._placed_monitor: str | None = None
        self._lock = threading.RLock()

    # -- wiring ------------------------------------------------------------
    def attach(
        self,
        window_factory: Callable[..., Any],
        screens_provider: Callable[[], list[Any]] | None = None,
    ) -> None:
        """Give the controller pywebview's factory once the shell exists."""
        self._window_factory = window_factory
        if screens_provider is not None:
            self._screens_provider = screens_provider

    def _screens(self) -> list[Any]:
        if self._screens_provider is None:
            return []
        try:
            return list(self._screens_provider() or [])
        except Exception:  # noqa: BLE001 - screens are best effort
            return []

    def _target_rect(self) -> tuple[overlay_helpers.Rect | None, str | None]:
        name = self.monitor
        if not name:
            with contextlib.suppress(Exception):
                from tracker.visibility import game_visible

                visibility = game_visible()
                name = visibility.monitor or None
        rect = overlay_helpers.monitor_rect(name)
        return rect, overlay_helpers.monitor_name(name)

    # -- lifecycle ---------------------------------------------------------
    def start(self, click_through: bool | None = None) -> dict[str, Any]:
        with self._lock:
            if self._window is not None:
                return {"ok": True, **self.status()}
            factory = self._window_factory
            if factory is None:
                return {"ok": False, "error": "Jendela desktop belum siap."}
            if click_through is not None:
                self.click_through = bool(click_through)
            rect, monitor = self._target_rect()
            x, y, screen = overlay_helpers.resolve_overlay_bounds(
                self._screens(), rect, self.width, self.height
            )
            options: dict[str, Any] = {
                "width": self.width,
                "height": self.height,
                "frameless": True,
                "on_top": True,
                "focus": False,
                "resizable": False,
                "easy_drag": True,
                "background_color": "#041013",
            }
            if screen is not None:
                options["screen"] = screen
                options["x"] = x
                options["y"] = y
            try:
                window = factory(self.title, overlay_url(self.url), **options)
            except Exception as exc:  # noqa: BLE001 - surface to the UI
                self._error = f"Overlay gagal dibuka: {exc}"
                return {"ok": False, "error": self._error}
            if window is None:
                self._error = "Overlay tidak tersedia di lingkungan ini."
                return {"ok": False, "error": self._error}
            self._window = window
            self._placed_monitor = monitor
            self._error = None
            with contextlib.suppress(Exception):
                window.events.shown.wait(10)
            # Wayland does not let a client position its own window, so the
            # initial x/y is ignored and the compositor centers it. Hyprland
            # can place it through hyprctl; elsewhere it stays centered.
            # The compositor registers the new toplevel a moment after GTK
            # shows it, so retry briefly instead of racing the client list.
            placed = pinned = False
            deadline = time.monotonic() + max(0.0, self.settle_seconds)
            while not (placed and pinned):
                if not placed and rect is not None:
                    with contextlib.suppress(Exception):
                        placed = bool(self._place(rect.x + x, rect.y + y, self.title))
                if not pinned:
                    with contextlib.suppress(Exception):
                        pinned = bool(self._pin(self.title))
                if (placed and pinned) or time.monotonic() >= deadline:
                    break
                time.sleep(0.15)
            if not placed and rect is not None:
                with contextlib.suppress(Exception):
                    window.move(x, y)
            if self.click_through:
                self._apply_click_through(True)
            return {"ok": True, **self.status()}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            window = self._window
            self._window = None
            self._placed_monitor = None
            if window is not None:
                with contextlib.suppress(Exception):
                    window.destroy()
            return {"ok": True, **self.status()}

    def _apply_click_through(self, enabled: bool) -> bool:
        window = self._window
        if window is None:
            return False
        native = getattr(window, "native", None)
        try:
            return bool(self._pass_through(native, enabled))
        except Exception:  # noqa: BLE001 - best effort per platform
            return False

    def set_click_through(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.click_through = bool(enabled)
            applied = self._apply_click_through(self.click_through)
            return {
                "ok": self._window is None or applied or not self.click_through,
                **self.status(),
                "applied": applied,
            }

    def status(self) -> dict[str, Any]:
        window = self._window
        running = window is not None
        return {
            "available": self._window_factory is not None,
            "running": running,
            "clickThrough": self.click_through if running else False,
            "monitor": self._placed_monitor,
            "error": self._error,
        }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--version", action="version", version=f"Astral Atlas {__version__}"
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="periksa sesi, dependensi sistem, backend capture, dan aset lalu keluar",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="buka UI di browser sistem, bukan jendela native",
    )
    parser.add_argument("--port", type=int, default=0, help="UI server port (0 = any free port)")
    parser.add_argument(
        "--tracker-port", type=int, default=DEFAULT_PORT, help="Tracker WebSocket port"
    )
    parser.add_argument("--backend", default="auto", help="Capture backend passed to the tracker")
    parser.add_argument("--fps", type=float, default=2.0, help="Tracker update rate")
    parser.add_argument(
        "--output",
        default=None,
        help="Monitor name for grim (default: focused monitor, then follow the game's monitor)",
    )
    parser.add_argument(
        "--game-class",
        default=None,
        metavar="TOKENS",
        help=(
            "Comma-separated window class tokens identifying the game "
            "(default: steam_app_, wuthering, client-win64; env WUWA_GAME_CLASSES)"
        ),
    )
    parser.add_argument(
        "--dist", type=Path, default=DIST, help="Built web UI directory (default: web/dist)"
    )
    parser.add_argument(
        "--dev",
        default=None,
        help="Open an existing dev server URL instead of the built bundle",
    )
    parser.add_argument(
        "--headless", action="store_true", help="Serve only (print the URL) without a window"
    )
    parser.add_argument(
        "--overlay",
        action="store_true",
        help="Open the always-on-top HUD overlay window when the app starts",
    )
    parser.add_argument(
        "--overlay-monitor",
        default=None,
        metavar="NAME",
        help="Monitor for the overlay (default: the monitor showing the game)",
    )
    parser.add_argument(
        "--overlay-click-through",
        action="store_true",
        help="Let pointer input pass through the overlay to the game",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.doctor:
        return run_doctor()
    control = TrackerControl(
        port=args.tracker_port,
        backend=args.backend,
        fps=args.fps,
        output=args.output,
        game_class=args.game_class,
    )
    overlay = OverlayController(
        monitor=args.overlay_monitor,
        click_through=args.overlay_click_through,
    )
    server: AppServer | None = None

    if args.dev:
        url = args.dev.rstrip("/")
        if not wait_for_server(url, timeout=5.0):
            print(f"error: dev server tidak merespons di {url}", file=sys.stderr)
            return 1
    else:
        if not (args.dist / "index.html").is_file():
            print(
                f"error: UI belum dibangun di {args.dist}\n"
                "Jalankan: cd web && npm install && npm run build",
                file=sys.stderr,
            )
            return 1
        port = args.port or find_free_port(DEFAULT_UI_PORT)
        overlay.url = ""
        server, _thread = serve(
            args.dist, control, args.tracker_port, ui_port=port, overlay=overlay
        )
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        if not wait_for_server(url, timeout=5.0):
            print(f"error: server UI tidak merespons di {url}", file=sys.stderr)
            server.shutdown()
            return 1
        overlay.url = url
        if args.headless:
            print(url, flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass
            finally:
                control.shutdown()
                server.shutdown()
            return 0

    overlay.url = url
    if args.browser:
        return browser_mode(url, control, server)

    try:
        import webview

        has_webview = True
    except ImportError:
        has_webview = False

    native_ok = has_webview
    if native_ok and sys.platform.startswith("linux"):
        native_ok = ensure_webkit_available()

    if not native_ok:
        helper = find_webkit_python() if sys.platform.startswith("linux") else None
        if helper is not None:
            python, script, detail = helper
            if args.overlay:
                print(
                    "peringatan: --overlay butuh pywebview; overlay dilewati "
                    "di mode helper WebKitGTK sistem.",
                    file=sys.stderr,
                )
            print(f"jendela  : {detail} via {python}", flush=True)
            command = window_helper_command(python, script, url)
            return run_window_helper(command, control, overlay, server)
        if not has_webview:
            message = (
                "error: pywebview belum terpasang.\n"
                "Jalankan: pip install pywebview\n"
                f"Atau jalankan ulang dengan --browser untuk membuka {url} di browser."
            )
            hint = "pywebview belum terpasang"
        else:
            message = (
                "error: WebKitGTK/PyGObject tidak ditemukan.\n"
                f"Install: {package_hint('window')}\n"
                f"Atau jalankan ulang dengan --browser untuk membuka {url} di browser."
            )
            hint = "WebKitGTK/PyGObject tidak ditemukan"
        print(message, file=sys.stderr)
        notify_failure("Astral Atlas tidak bisa membuka jendela", hint)
        control.shutdown()
        if server is not None:
            with contextlib.suppress(Exception):
                server.shutdown()
        return 1

    webview.create_window(
        APP_TITLE,
        url,
        width=1440,
        height=900,
        min_size=(980, 640),
        background_color="#041013",
    )
    overlay.attach(webview.create_window, lambda: webview.screens)
    if args.overlay:
        def open_overlay() -> None:
            # Wait for the main window to be shown so the overlay is created
            # from the GUI thread (pywebview child windows use idle_add).
            with contextlib.suppress(Exception):
                webview.windows[0].events.shown.wait(15)
            overlay.start()

        threading.Thread(target=open_overlay, daemon=True).start()
    try:
        # private_mode=False + a stable storage directory is what makes the
        # "found" marks, the active chart and the dot offsets survive a
        # restart: pywebview's default private mode disables localStorage.
        webview.start(private_mode=False, storage_path=str(default_storage_path()))
    except Exception as exc:  # noqa: BLE001 - surface a useful hint
        print(f"error: jendela aplikasi gagal dibuka: {exc}", file=sys.stderr)
        return 1
    finally:
        overlay.stop()
        control.shutdown()
        if not args.dev and server is not None:
            with contextlib.suppress(Exception):
                server.shutdown()
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
