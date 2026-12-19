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
import socket
import socketserver
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.control import DEFAULT_PORT, TrackerControl  # noqa: E402
from tracker.paths import bundle_root  # noqa: E402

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
    ) -> None:
        self.root = root
        self.control = control
        self.tracker_port = tracker_port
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
        if not route.startswith("/api/tracker"):
            return False
        if not is_loopback(self.client_address[0]):
            self._json(403, {"error": "control API hanya untuk localhost"})
            return True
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
    root: Path, control: TrackerControl, tracker_port: int, ui_port: int = 0
) -> tuple[AppServer, threading.Thread]:
    server = AppServer(
        ("127.0.0.1", ui_port), root=root, control=control, tracker_port=tracker_port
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


def ensure_webkit_available() -> bool:
    """Make ``gi`` importable for pywebview's GTK backend on Linux.

    ``pywebview`` uses WebKitGTK through PyGObject, which distros ship in the
    system ``site-packages`` rather than the project venv. Appending the system
    directory keeps the venv's own packages first and is a no-op when the venv
    already has PyGObject (or on Windows/macOS, where pywebview does not use gi).
    """
    if not sys.platform.startswith("linux"):
        return True
    try:
        import gi  # noqa: F401
        return True
    except ImportError:
        pass
    candidates: list[Path] = []
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    for base in ("/usr/lib", "/usr/local/lib", "/usr/lib64"):
        candidates.append(Path(base) / version / "site-packages")
        candidates.append(Path(base) / "python3" / "dist-packages")
    for candidate in candidates:
        if (candidate / "gi").is_dir() and str(candidate) not in sys.path:
            sys.path.append(str(candidate))
            break
    try:
        import gi  # noqa: F401
    except ImportError:
        return False
    return True


def default_storage_path() -> Path:
    """Where the webview keeps cookies/localStorage between launches."""
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "AstralAtlas"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "AstralAtlas"
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "astral-atlas"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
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
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    control = TrackerControl(
        port=args.tracker_port,
        backend=args.backend,
        fps=args.fps,
        output=args.output,
        game_class=args.game_class,
    )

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
        server, _thread = serve(
            args.dist, control, args.tracker_port, ui_port=port
        )
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        if not wait_for_server(url, timeout=5.0):
            print(f"error: server UI tidak merespons di {url}", file=sys.stderr)
            server.shutdown()
            return 1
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

    try:
        import webview
    except ImportError:
        print(
            "error: pywebview belum terpasang.\n"
            "Jalankan: pip install pywebview\n"
            f"Atau buka {url} di browser.",
            file=sys.stderr,
        )
        return 1
    if sys.platform.startswith("linux") and not ensure_webkit_available():
        print(
            "error: WebKitGTK/PyGObject tidak ditemukan.\n"
            "Install: sudo pacman -S webkit2gtk-4.1 python-gobject  "
            "(Debian/Ubuntu: gir1.2-webkit2-4.1 python3-gi)\n"
            f"Atau buka {url} di browser.",
            file=sys.stderr,
        )
        return 1

    webview.create_window(
        APP_TITLE,
        url,
        width=1440,
        height=900,
        min_size=(980, 640),
        background_color="#041013",
    )
    try:
        # private_mode=False + a stable storage directory is what makes the
        # "found" marks, the active chart and the dot offsets survive a
        # restart: pywebview's default private mode disables localStorage.
        webview.start(private_mode=False, storage_path=str(default_storage_path()))
    except Exception as exc:  # noqa: BLE001 - surface a useful hint
        print(f"error: jendela aplikasi gagal dibuka: {exc}", file=sys.stderr)
        return 1
    finally:
        control.shutdown()
        if not args.dev:
            with contextlib.suppress(Exception):
                server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
