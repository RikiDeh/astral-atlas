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
import itertools
import json
import os
import queue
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
from collections.abc import Callable, Mapping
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
from tracker.hotkeys import DEFAULT_KEYS as DEFAULT_HOTKEY_KEYS  # noqa: E402
from tracker.hotkeys import (  # noqa: E402
    QUICK_MARK,
    TOGGLE_CLICK_THROUGH,
    TOGGLE_OVERLAY,
    HotkeyManager,
    parse_spec,
)
from tracker.paths import bundle_root, system_env  # noqa: E402

DIST = bundle_root() / "web" / "dist"
APP_NAME = "Astral Atlas · WuWa Live"
APP_TITLE = "Astral Atlas"
#: Prefix for protocol lines from ``tracker/window_helper.py``.
HELPER_PREFIX = "@@astral@@"


#: Preferred UI port. A stable origin keeps ``localStorage`` (found marks, the
#: active chart, dot offsets) between launches; the OS picks another port if
#: this one is taken, so the app still starts when two copies run.
DEFAULT_UI_PORT = 17500


def find_free_port(preferred: int = 0) -> int:
    """Return a free loopback TCP port, preferring ``preferred`` when given."""
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            # No SO_REUSEADDR here: on Windows it lets a probe bind a port that
            # another socket is already listening on, so the busy check fails.
            try:
                sock.bind(("127.0.0.1", candidate))
            except OSError:
                continue
            return int(sock.getsockname()[1])
    raise OSError("no free loopback port available")


def is_loopback(address: str | None) -> bool:
    return address in ("127.0.0.1", "::1", "::ffff:127.0.0.1", None)


def empty_hotkey_status() -> dict[str, Any]:
    return {
        "available": False,
        "backend": "none",
        "keys": dict(DEFAULT_HOTKEY_KEYS),
        "bindings": [],
        "notes": ["global hotkeys disabled"],
    }


def dispatch_hotkey(server: AppServer, action: str) -> tuple[int, dict[str, Any]]:
    """Run one hotkey action (used by loopback endpoints and in-process backends)."""
    if action not in (QUICK_MARK, TOGGLE_OVERLAY, TOGGLE_CLICK_THROUGH):
        return 404, {"error": "endpoint tidak dikenal"}
    if action == QUICK_MARK:
        # The main UI owns the marker list and localStorage; it reacts to the
        # event even while the game has keyboard focus.
        server.events.publish({"type": QUICK_MARK})
        return 200, {"ok": True, "action": action}
    overlay = server.overlay
    if overlay is None:
        return 409, {"ok": False, "error": "overlay belum siap"}
    if action == TOGGLE_CLICK_THROUGH:
        result = overlay.set_click_through(not overlay.click_through)
        return (200 if result.get("ok") else 500), result
    if action == TOGGLE_OVERLAY:
        def toggle() -> None:
            if overlay.status().get("running"):
                overlay.stop()
            else:
                overlay.start()

        threading.Thread(target=toggle, daemon=True).start()
        return 202, {"ok": True, "action": action}
    return 404, {"error": "endpoint tidak dikenal"}


class EventHub:
    """Fan-out queue for server-sent events to the open UI windows.

    Hotkeys arrive from outside the WebView (``curl`` -> loopback POST), so the
    shell pushes them to the page over ``GET /api/events``. Each subscriber
    gets its own bounded queue; a slow client drops events instead of blocking
    the hotkey handler.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        subscriber: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=32)
        with self._lock:
            self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.discard(subscriber)

    def publish(self, event: dict[str, Any]) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                subscriber.put_nowait(event)
            except queue.Full:
                continue


def default_collected_path() -> Path:
    """Where the found-marker set is stored by the desktop shell."""
    return default_storage_path() / "collected.json"


class CollectedStore:
    """Authoritative found-marker ids shared by every UI window.

    Two WebKit windows (the main map and the overlay) may not share a
    localStorage/WebContext, so the desktop shell owns the set, persists it to
    ``collected.json`` and stamps every change with a monotonic revision. The
    web UI reads it once and listens for ``collected-changed`` SSE events.
    """

    MAX_IDS = 100_000
    MAX_ID_LENGTH = 256

    def __init__(
        self, path: Path | None = None, *, persist: bool = True
    ) -> None:
        self.path = path or default_collected_path()
        self.persist = persist
        self._lock = threading.RLock()
        self._ids: list[str] = self._load() if persist else []
        self._revision = 0

    @classmethod
    def _clean_ids(cls, value: object) -> list[str]:
        if isinstance(value, dict):
            value = value.get("ids")
        if not isinstance(value, list):
            return []
        seen: set[str] = set()
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str):
                continue
            marker_id = item.strip()
            if (
                not marker_id
                or len(marker_id) > cls.MAX_ID_LENGTH
                or marker_id in seen
            ):
                continue
            seen.add(marker_id)
            cleaned.append(marker_id)
            if len(cleaned) >= cls.MAX_IDS:
                break
        return cleaned

    def _load(self) -> list[str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return self._clean_ids(data)

    def _save_locked(self) -> None:
        if not self.persist:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(self.path.name + ".tmp")
            temp.write_text(
                json.dumps({"revision": self._revision, "ids": self._ids}),
                encoding="utf-8",
            )
            os.replace(temp, self.path)
        except OSError:
            # Keep the in-memory list working even when the disk is read-only.
            pass

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"ids": list(self._ids), "revision": self._revision}

    def toggle(self, marker_id: str) -> dict[str, Any]:
        marker_id = marker_id.strip()
        with self._lock:
            if marker_id in self._ids:
                self._ids = [item for item in self._ids if item != marker_id]
            else:
                self._ids.append(marker_id)
                if len(self._ids) > self.MAX_IDS:
                    self._ids = self._ids[-self.MAX_IDS :]
            self._revision += 1
            self._save_locked()
            return {"ids": list(self._ids), "revision": self._revision}

    def replace(self, value: object) -> dict[str, Any]:
        ids = self._clean_ids(value)
        with self._lock:
            self._ids = ids
            self._revision += 1
            self._save_locked()
            return {"ids": list(self._ids), "revision": self._revision}

    def clear(self) -> dict[str, Any]:
        with self._lock:
            self._ids = []
            self._revision += 1
            self._save_locked()
            return {"ids": list(self._ids), "revision": self._revision}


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
        hotkeys: HotkeyManager | None = None,
        collected: CollectedStore | None = None,
    ) -> None:
        self.root = root
        self.control = control
        self.tracker_port = tracker_port
        self.overlay = overlay
        self.hotkeys = hotkeys
        self.collected = collected or CollectedStore(persist=False)
        self.events = EventHub()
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
        if (
            not route.startswith("/api/tracker")
            and not route.startswith("/api/overlay")
            and not route.startswith("/api/hotkey")
            and not route.startswith("/api/collected")
        ):
            return False
        if not is_loopback(self.client_address[0]):
            self._json(403, {"error": "control API hanya untuk localhost"})
            return True
        if route.startswith("/api/collected"):
            return self._handle_collected_api(route, method)
        if route.startswith("/api/hotkey"):
            return self._handle_hotkey_api(route, method)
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
        hotkey_status = (
            self.server.hotkeys.status()
            if self.server.hotkeys is not None
            else empty_hotkey_status()
        )
        if overlay is None:
            self._json(
                200,
                {
                    "available": False,
                    "running": False,
                    "clickThrough": False,
                    "error": None,
                    "hotkey": hotkey_status,
                },
            )
            return True
        if tail == "/status" and method == "GET":
            self._json(200, {**overlay.status(), "hotkey": hotkey_status})
            return True
        if tail in ("/start", "/stop", "/click-through", "/opacity") and method == "POST":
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
            if tail == "/opacity":
                try:
                    value = float(body["opacity"])
                except (KeyError, TypeError, ValueError):
                    self._json(400, {"error": "opacity (0.2..1.0) diperlukan"})
                    return True
                result = overlay.set_opacity(value)
                self._json(200 if result.get("ok") else 500, result)
                return True
            if "clickThrough" not in body:
                self._json(400, {"error": "clickThrough (boolean) diperlukan"})
                return True
            result = overlay.set_click_through(bool(body.get("clickThrough")))
            self._json(200 if result.get("ok") else 500, result)
            return True
        self._json(404, {"error": "endpoint tidak dikenal"})
        return True

    def _handle_collected_api(self, route: str, method: str) -> bool:
        """Shared found-marker store for the main map and the mini-map."""
        store = self.server.collected
        tail = route[len("/api/collected") :] or "/"
        if tail == "/" and method == "GET":
            self._json(200, store.snapshot())
            return True
        if tail in ("/toggle", "/replace", "/clear") and method == "POST":
            if not self._origin_ok():
                self._json(403, {"error": "origin tidak diizinkan"})
                return True
            body = self._read_json_body()
            source = body.get("source")
            source_id = source if isinstance(source, str) and len(source) <= 64 else None
            if tail == "/toggle":
                marker_id = body.get("id")
                if (
                    not isinstance(marker_id, str)
                    or not marker_id.strip()
                    or len(marker_id.strip()) > store.MAX_ID_LENGTH
                ):
                    self._json(400, {"error": "id marker diperlukan"})
                    return True
                result = store.toggle(marker_id)
            elif tail == "/replace":
                if not isinstance(body.get("ids"), list):
                    self._json(400, {"error": "ids (array) diperlukan"})
                    return True
                result = store.replace(body.get("ids"))
            else:
                result = store.clear()
            event = {
                "type": "collected-changed",
                "ids": result["ids"],
                "revision": result["revision"],
            }
            if source_id:
                event["source"] = source_id
            self.server.events.publish(event)
            self._json(200, {"ok": True, **result})
            return True
        self._json(404, {"error": "endpoint tidak dikenal"})
        return True

    def _handle_hotkey_api(self, route: str, method: str) -> bool:
        tail = route[len("/api/hotkey") :] or "/status"
        manager = self.server.hotkeys
        if tail == "/status" and method == "GET":
            self._json(
                200,
                manager.status() if manager is not None else empty_hotkey_status(),
            )
            return True
        if tail == "/keys" and method == "POST":
            if not self._origin_ok():
                self._json(403, {"error": "origin tidak diizinkan"})
                return True
            if manager is None:
                self._json(409, {"ok": False, "error": "hotkey dinonaktifkan"})
                return True
            request = self._read_json_body().get("keys")
            updated = merge_hotkey_keys(manager.keys, request)
            if updated is None:
                self._json(400, {"error": "format hotkey tidak valid (contoh: ALT + Q)"})
                return True
            save_hotkey_keys(updated)
            status = manager.set_keys(updated)
            self._json(200, {"ok": True, **status})
            return True
        action = tail.lstrip("/")
        if method == "POST" and action in (QUICK_MARK, TOGGLE_OVERLAY, TOGGLE_CLICK_THROUGH):
            if not self._origin_ok():
                self._json(403, {"error": "origin tidak diizinkan"})
                return True
            code, payload = dispatch_hotkey(self.server, action)
            self._json(code, payload)
            return True
        self._json(404, {"error": "endpoint tidak dikenal"})
        return True

    def _handle_events(self) -> None:
        """Server-sent events stream consumed by the UI's ``EventSource``."""
        if not is_loopback(self.client_address[0]):
            self._json(403, {"error": "control API hanya untuk localhost"})
            return
        self.protocol_version = "HTTP/1.1"
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        subscriber = self.server.events.subscribe()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    event = subscriber.get(timeout=15.0)
                except queue.Empty:
                    payload = b": ping\n\n"
                else:
                    payload = f"data: {json.dumps(event)}\n\n".encode()
                self.wfile.write(payload)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.server.events.unsubscribe(subscriber)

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
        if route == "/api/events":
            self._handle_events()
            return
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
    hotkeys: HotkeyManager | None = None,
    collected: CollectedStore | None = None,
) -> tuple[AppServer, threading.Thread]:
    server = AppServer(
        ("127.0.0.1", ui_port),
        root=root,
        control=control,
        tracker_port=tracker_port,
        overlay=overlay,
        hotkeys=hotkeys,
        collected=collected,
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


def app_settings_path() -> Path:
    return default_storage_path() / "settings.json"


def read_app_settings(path: Path | None = None) -> dict[str, Any]:
    target = path or app_settings_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_app_settings(settings: dict[str, Any], path: Path | None = None) -> bool:
    target = path or app_settings_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(".tmp")
        temp.write_text(json.dumps(settings, indent=2), encoding="utf-8")
        os.replace(temp, target)
    except OSError:
        return False
    return True


def merge_hotkey_keys(
    base: Mapping[str, str], update: object
) -> dict[str, str] | None:
    """Validate a partial/full hotkey keymap; ``None`` means invalid."""
    if not isinstance(update, dict):
        return None
    merged = {action: base.get(action, spec) for action, spec in DEFAULT_HOTKEY_KEYS.items()}
    for action, spec in update.items():
        if action not in DEFAULT_HOTKEY_KEYS or not isinstance(spec, str):
            return None
        if parse_spec(spec) is None:
            return None
        merged[action] = spec.strip()
    return merged


def load_hotkey_keys(path: Path | None = None) -> dict[str, str]:
    settings = read_app_settings(path)
    stored = settings.get("hotkeys")
    return merge_hotkey_keys(DEFAULT_HOTKEY_KEYS, stored) or dict(DEFAULT_HOTKEY_KEYS)


def save_hotkey_keys(keys: Mapping[str, str], path: Path | None = None) -> bool:
    settings = read_app_settings(path)
    settings["hotkeys"] = dict(keys)
    return write_app_settings(settings, path)


def load_overlay_prefs(path: Path | None = None) -> dict[str, Any]:
    """Saved overlay geometry/opacity (so corner resize and moves survive restart)."""
    defaults: dict[str, Any] = {
        "width": overlay_helpers.OVERLAY_WIDTH,
        "height": overlay_helpers.OVERLAY_HEIGHT,
        "opacity": 1.0,
        "offset_x": 0,
        "offset_y": 0,
    }
    saved = read_app_settings(path).get("overlay")
    if not isinstance(saved, dict):
        return defaults
    with contextlib.suppress(TypeError, ValueError):
        width = int(saved.get("width", defaults["width"]))
        height = int(saved.get("height", defaults["height"]))
        defaults["width"] = max(220, min(2400, width))
        defaults["height"] = max(160, min(2400, height))
    with contextlib.suppress(TypeError, ValueError):
        defaults["opacity"] = max(0.2, min(1.0, float(saved.get("opacity", 1.0))))
    with contextlib.suppress(TypeError, ValueError):
        defaults["offset_x"] = max(-10000, min(10000, int(saved.get("offset_x", 0))))
        defaults["offset_y"] = max(-10000, min(10000, int(saved.get("offset_y", 0))))
    return defaults


def save_overlay_prefs(prefs: dict[str, Any], path: Path | None = None) -> bool:
    settings = read_app_settings(path)
    settings["overlay"] = dict(prefs)
    return write_app_settings(settings, path)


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


class HelperChannel:
    """Line protocol to ``tracker/window_helper.py`` (system Python).

    The helper owns the main window and, on request, the compact HUD overlay.
    The shell writes one JSON object per line to the helper's stdin and reads
    prefixed JSON replies from its stdout, so the overlay works even when the
    bundle's pywebview cannot import ``gi``. Replies are matched by ``id`` with
    a timeout; helper stderr is forwarded to ours so GTK warnings stay visible.
    """

    def __init__(self, process: subprocess.Popen[str], prefix: str) -> None:
        self.process = process
        self.prefix = prefix
        self._responses: dict[str, dict[str, Any]] = {}
        self._events: dict[str, threading.Event] = {}
        self._ready = False
        self._lock = threading.Lock()
        self._closed = False
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._forward_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        stream = self.process.stdout
        if stream is None:
            return
        for raw in stream:
            line = raw.strip()
            if not line.startswith(self.prefix):
                continue
            try:
                payload = json.loads(line[len(self.prefix) :])
            except ValueError:
                continue
            if not isinstance(payload, dict):
                continue
            if payload.get("event") == "ready":
                with self._lock:
                    self._ready = True
                    event = self._events.get("ready")
                if event is not None:
                    event.set()
                continue
            request_id = payload.get("id")
            if isinstance(request_id, str):
                with self._lock:
                    self._responses[request_id] = payload
                    event = self._events.get(request_id)
                if event is not None:
                    event.set()

    def _forward_stderr(self) -> None:
        stream = self.process.stderr
        if stream is None:
            return
        for raw in stream:
            line = raw.rstrip("\n")
            if line:
                print(f"helper: {line}", file=sys.stderr, flush=True)

    def wait_ready(self, timeout: float = 10.0) -> bool:
        """Wait for the helper's ready line; bail out if it exits first.

        The ready line can arrive before this call (the reader thread starts
        in ``__init__``), so the flag is checked under the lock rather than
        relying on an event that may have been created too late.
        """
        with self._lock:
            if self._ready:
                return True
            event = self._events.setdefault("ready", threading.Event())
        deadline = time.monotonic() + max(0.0, timeout)
        while time.monotonic() < deadline:
            if event.wait(0.05):
                return True
            with self._lock:
                if self._ready:
                    return True
            if self.process.poll() is not None:
                with self._lock:
                    return self._ready
        return self._ready

    def request(
        self, payload: dict[str, Any], timeout: float = 6.0
    ) -> dict[str, Any] | None:
        if self._closed:
            return None
        request_id = f"r{next(_COUNTER)}"
        message = {**payload, "id": request_id}
        event = threading.Event()
        with self._lock:
            self._events[request_id] = event
        try:
            assert self.process.stdin is not None
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError):
            return None
        if not event.wait(timeout):
            return None
        with self._lock:
            response = self._responses.pop(request_id, None)
            self._events.pop(request_id, None)
        return response

    def close(self) -> None:
        self._closed = True
        with contextlib.suppress(Exception):
            if self.process.stdin is not None:
                self.process.stdin.close()


class HelperOverlayWindow:
    """Overlay handle backed by the helper protocol, shaped like a window.

    ``OverlayController`` only needs ``events.shown``, ``move`` and ``destroy``;
    this adapter forwards them to the helper and records click-through state so
    ``OverlayController.status()`` reports what the helper actually applied.
    """

    def __init__(
        self,
        channel: HelperChannel,
        title: str,
        url: str,
        *,
        width: int,
        height: int,
        x: int = 0,
        y: int = 0,
        click_through: bool = False,
        opacity: float = 1.0,
    ) -> None:
        self.channel = channel
        self.title = title
        self.url = url
        self.width = width
        self.height = height
        self.x = x
        self.y = y
        self.click_through = click_through
        self.destroyed = False
        self.events = _HelperEvents()
        self.pass_through_applied = False
        self.opacity = opacity
        response = channel.request(
            {
                "cmd": "overlay-start",
                "url": url,
                "title": title,
                "width": width,
                "height": height,
                "x": x,
                "y": y,
                "clickThrough": click_through,
                "opacity": opacity,
            }
        )
        if response is None or not response.get("ok"):
            raise RuntimeError(
                (response or {}).get("error", "helper tidak merespons")
                if isinstance(response, dict)
                else "helper tidak merespons"
            )
        self.pass_through_applied = bool(response.get("passThrough"))
        self.events.shown.set()

    def move(self, x: int, y: int) -> None:
        self.x, self.y = int(x), int(y)
        self.channel.request({"cmd": "overlay-move", "x": self.x, "y": self.y})

    def nudge(self, dx: int, dy: int) -> dict[str, Any]:
        """Move the window by ``dx``/``dy`` (border drag from the UI)."""
        self.x += int(dx)
        self.y += int(dy)
        return self.channel.request({"cmd": "overlay-move", "x": self.x, "y": self.y}) or {}

    def resize(self, width: int, height: int) -> dict[str, Any]:
        """Resize the window (corner handle from the UI)."""
        self.width = max(220, int(width))
        self.height = max(160, int(height))
        return (
            self.channel.request(
                {
                    "cmd": "overlay-resize",
                    "width": self.width,
                    "height": self.height,
                }
            )
            or {}
        )

    def set_pass_through(self, enabled: bool) -> bool:
        response = self.channel.request(
            {"cmd": "overlay-click-through", "enabled": bool(enabled)}
        )
        if response is None:
            return False
        self.pass_through_applied = bool(response.get("passThrough"))
        return self.pass_through_applied

    def set_opacity(self, opacity: float) -> bool:
        response = self.channel.request(
            {"cmd": "overlay-opacity", "opacity": float(opacity)}
        )
        if response is None:
            return False
        self.opacity = float(response.get("opacity", self.opacity))
        return bool(response.get("applied"))

    def destroy(self) -> None:
        if self.destroyed:
            return
        self.destroyed = True
        self.channel.request({"cmd": "overlay-stop"})


class _HelperEvents:
    """Minimal stand-in for pywebview's ``window.events`` namespace."""

    def __init__(self) -> None:
        self.shown = _ShownEvent()


class _ShownEvent:
    """Minimal stand-in for pywebview's ``window.events.shown``."""

    def __init__(self) -> None:
        self._set = False

    def set(self) -> None:
        self._set = True

    def wait(self, timeout: float | None = None) -> bool:
        return self._set


_COUNTER = itertools.count(1)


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
    *,
    start_overlay: bool = False,
) -> int:
    """Run the helper window process, wire its overlay channel and clean up."""
    try:
        process = subprocess.Popen(
            command,
            env=system_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
    except OSError as exc:
        print(f"error: gagal membuka jendela helper WebKitGTK: {exc}", file=sys.stderr)
        control.shutdown()
        if server is not None:
            with contextlib.suppress(Exception):
                server.shutdown()
        return 1

    channel = HelperChannel(process, HELPER_PREFIX)
    if channel.wait_ready(timeout=10.0):
        def factory(title: str, url: str, **options: Any) -> HelperOverlayWindow:
            return HelperOverlayWindow(
                channel,
                title,
                url,
                width=int(options.get("width", overlay.width)),
                height=int(options.get("height", overlay.height)),
                x=int(options.get("x", 0)),
                y=int(options.get("y", 0)),
                click_through=overlay.click_through,
                opacity=overlay.opacity,
            )

        # The helper page talks to the shell over WebKit's script message
        # channel ``astral``; window_helper forwards move/resize to GTK.

        overlay.attach(
            factory,
            screens_provider=lambda: [
                _ScreenRect(rect.x, rect.y, rect.width, rect.height)
                for rect in overlay_helpers.monitor_rects()
            ],
        )
        if start_overlay:
            def open_helper_overlay() -> None:
                result = overlay.start()
                if not result.get("ok"):
                    print(
                        f"peringatan: overlay gagal dibuka: {result.get('error', '-')}",
                        file=sys.stderr,
                    )

            threading.Thread(target=open_helper_overlay, daemon=True).start()
    else:
        print(
            "peringatan: helper WebKitGTK tidak mengirim sinyal siap; overlay dimatikan.",
            file=sys.stderr,
        )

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
        channel.close()
        control.shutdown()
        if server is not None:
            with contextlib.suppress(Exception):
                server.shutdown()
    if code not in (0, None):
        print(f"error: jendela helper WebKitGTK keluar dengan kode {code}", file=sys.stderr)
        return 1
    return 0


class _ScreenRect:
    """pywebview-like screen object built from a Hyprland monitor rect."""

    def __init__(self, x: int, y: int, width: int, height: int) -> None:
        self.x = x
        self.y = y
        self.width = width
        self.height = height


def bind_overlay_to_main_window(main_window: Any, overlay: OverlayController) -> bool:
    """Close the overlay together with the main map window.

    In pywebview's GTK backend each window is just a ``Gtk.Window`` inside one
    ``Gtk.Application``: closing the main window only destroys that window, so
    without this hook the always-on-top overlay stayed open like a separate app
    (and the process kept running). The WebKitGTK helper quits its whole
    ``Gtk.main`` loop on the main window, so only the pywebview path needs it.
    """
    events = getattr(main_window, "events", None)
    closed = getattr(events, "closed", None)
    if closed is None:
        return False

    def close_overlay(*_args: object) -> None:
        with contextlib.suppress(Exception):
            overlay.stop()

    closed += close_overlay
    return True


def overlay_url(url: str) -> str:
    """Append ``overlay=1`` to the app URL so the UI renders the compact HUD."""
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}overlay=1"


def _on_hyprland() -> bool:
    return bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"))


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
        configure: Callable[..., bool] | None = None,
        pass_through: Callable[[Any, bool], bool] | None = None,
        set_opacity: Callable[[Any, float], bool] | None = None,
        opacity: float = 1.0,
        offset: tuple[int, int] = (0, 0),
        persist: Callable[[dict[str, Any]], None] | None = None,
        settle_seconds: float = 2.5,
    ) -> None:
        self.url = url
        self.title = title
        self.width = int(width)
        self.height = int(height)
        self.monitor = monitor
        self.click_through = bool(click_through)
        self.click_through_applied = False
        self.opacity = max(0.2, min(1.0, float(opacity)))
        self.offset_x = int(offset[0])
        self.offset_y = int(offset[1])
        self._persist = persist
        self.settle_seconds = settle_seconds
        self._screens_provider = screens_provider
        self._window_factory = window_factory
        self._pin = pin or overlay_helpers.pin_on_hyprland
        self._place = place or overlay_helpers.place_on_hyprland
        platform_placement = (
            configure is None
            and place is None
            and pin is None
            and not _on_hyprland()
        )
        # Off Hyprland, pywebview/GTK own placement (X11/Windows) or the
        # compositor centers the window (other Wayland): no compositor loop.
        self._platform_placement = platform_placement
        if configure is not None:
            self._configure = configure
        elif place is None and pin is None and not platform_placement:
            # Default path: float, size, place and pin in one compositor call
            # so Hyprland does not leave the overlay tiled at a random size.
            self._configure = overlay_helpers.configure_on_hyprland
        else:
            self._configure = None
        self._pass_through = pass_through or overlay_helpers.pass_through
        self._set_opacity = set_opacity or overlay_helpers.set_opacity
        self._window: Any | None = None
        self._error: str | None = None
        self._placed_monitor: str | None = None
        self._placement: str | None = None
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
            x += self.offset_x
            y += self.offset_y
            options: dict[str, Any] = {
                "width": self.width,
                "height": self.height,
                "frameless": True,
                "on_top": True,
                "focus": False,
                "resizable": False,
                # The mini-map owns pointer drags (pan the map), so the
                # frameless window must not drag itself under the cursor.
                "easy_drag": False,
                "background_color": "#041013",
                # Border/corner handles in the page move and resize the window.
                "js_api": OverlayBridge(self),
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
            configured = False
            deadline = time.monotonic() + max(0.0, self.settle_seconds)
            if self._platform_placement:
                # X11/Windows: GTK/WinForms move() positions the window and
                # ``on_top`` pins it; Wayland without a compositor API keeps
                # the compositor's default position (honest monitor=None).
                placed = pinned = True
                if rect is not None:
                    with contextlib.suppress(Exception):
                        window.move(rect.x + x, rect.y + y)
            while not (placed and pinned):
                if (
                    self._configure is not None
                    and rect is not None
                    and not placed
                    and not pinned
                ):
                    with contextlib.suppress(Exception):
                        if self._configure(
                            rect.x + x,
                            rect.y + y,
                            self.width,
                            self.height,
                            self.title,
                        ):
                            placed = pinned = configured = True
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
            if configured and placed and pinned:
                self._placement = "hyprland"
            elif placed and rect is not None:
                self._placement = "window"
            else:
                self._placement = "default"
            if self.click_through:
                self.click_through_applied = self._apply_click_through(True)
            if self.opacity < 1.0:
                self._apply_opacity(self.opacity)
            return {"ok": True, **self.status()}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            window = self._window
            self._window = None
            self._placed_monitor = None
            self._placement = None
            if window is not None:
                with contextlib.suppress(Exception):
                    window.destroy()
            return {"ok": True, **self.status()}

    def _apply_click_through(self, enabled: bool) -> bool:
        window = self._window
        if window is None:
            return False
        # Helper-window overlays (system WebKitGTK) own the GTK window on the
        # other side of the pipe, so they expose set_pass_through() directly.
        direct = getattr(window, "set_pass_through", None)
        if callable(direct):
            try:
                return bool(direct(enabled))
            except Exception:  # noqa: BLE001 - helper may have exited
                return False
        native = getattr(window, "native", None)
        try:
            return bool(self._pass_through(native, enabled))
        except Exception:  # noqa: BLE001 - best effort per platform
            return False

    def _apply_opacity(self, value: float) -> bool:
        window = self._window
        if window is None:
            return False
        direct = getattr(window, "set_opacity", None)
        if callable(direct):
            try:
                return bool(direct(value))
            except Exception:  # noqa: BLE001 - helper may have exited
                return False
        native = getattr(window, "native", None)
        try:
            return bool(self._set_opacity(native, value))
        except Exception:  # noqa: BLE001 - best effort per platform
            return False

    def _save(self) -> None:
        if self._persist is None:
            return
        with contextlib.suppress(Exception):
            self._persist(
                {
                    "width": self.width,
                    "height": self.height,
                    "opacity": self.opacity,
                    "offset_x": self.offset_x,
                    "offset_y": self.offset_y,
                }
            )

    def set_click_through(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.click_through = bool(enabled)
            applied = self._apply_click_through(self.click_through)
            self.click_through_applied = applied
            return {
                "ok": self._window is None or applied or not self.click_through,
                **self.status(),
                "applied": applied,
            }

    def set_opacity(self, opacity: float) -> dict[str, Any]:
        with self._lock:
            self.opacity = max(0.2, min(1.0, float(opacity)))
            applied = self._apply_opacity(self.opacity) if self._window is not None else False
            self._save()
            return {
                "ok": self._window is None or applied,
                **self.status(),
                "applied": applied,
            }

    def border_move(self, dx: int, dy: int) -> dict[str, Any]:
        """Move the overlay window by ``dx``/``dy`` from the UI border."""
        with self._lock:
            window = self._window
            if window is None:
                return {"ok": False, "error": "overlay belum aktif"}
            nudge = getattr(window, "nudge", None)
            if callable(nudge):
                nudge(dx, dy)
            elif not overlay_helpers.move_by_on_hyprland(
                int(dx), int(dy), self.title
            ):
                # Wayland compositors ignore client-side moves; Hyprland was
                # handled above, other compositors/X11 use the window API.
                x = int(getattr(window, "x", 0) or 0) + int(dx)
                y = int(getattr(window, "y", 0) or 0) + int(dy)
                with contextlib.suppress(Exception):
                    window.move(x, y)
            self.offset_x += int(dx)
            self.offset_y += int(dy)
            self._save()
            return {"ok": True}

    def border_resize(self, width: int, height: int) -> dict[str, Any]:
        """Resize the overlay window from the UI corner handle."""
        with self._lock:
            window = self._window
            if window is None:
                return {"ok": False, "error": "overlay belum aktif"}
            width = max(220, int(width))
            height = max(160, int(height))
            resizer = getattr(window, "resize", None)
            if callable(resizer) and hasattr(window, "channel"):
                # Helper-backed overlay: the helper owns GTK/Hyprland resizing.
                resizer(width, height)
            elif not overlay_helpers.resize_on_hyprland(
                width, height, self.title
            ):
                if callable(resizer):
                    with contextlib.suppress(Exception):
                        resizer(width, height)
                else:
                    with contextlib.suppress(Exception):
                        window.resize(width, height)
            self.width = width
            self.height = height
            self._save()
            return {"ok": True, "width": width, "height": height}

    def status(self) -> dict[str, Any]:
        window = self._window
        running = window is not None
        return {
            "available": self._window_factory is not None,
            "running": running,
            "clickThrough": self.click_through if running else False,
            "clickThroughApplied": self.click_through_applied if running else False,
            "opacity": self.opacity,
            "monitor": self._placed_monitor,
            "placement": self._placement if running else None,
            "error": self._error,
        }


class OverlayBridge:
    """Small object exposed to the overlay page as ``window.pywebview.api``.

    The mini-map's border calls :meth:`move_overlay` and :meth:`resize_overlay`
    so the frameless window can be dragged/resized from the UI itself. Works
    with pywebview (``js_api``) and with the system WebKitGTK helper (the
    window adapter forwards over the stdin/stdout protocol).
    """

    def __init__(self, controller: OverlayController) -> None:
        self._controller = controller

    def move_overlay(self, dx: int, dy: int) -> dict[str, Any]:
        return self._controller.border_move(int(dx), int(dy))

    def resize_overlay(self, width: int, height: int) -> dict[str, Any]:
        return self._controller.border_resize(int(width), int(height))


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
    parser.add_argument(
        "--no-hotkeys",
        action="store_true",
        help="Disable all global hotkey backends (in-app hotkeys still work)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.doctor:
        return run_doctor()
    overlay_helpers.enable_high_dpi()
    control = TrackerControl(
        port=args.tracker_port,
        backend=args.backend,
        fps=args.fps,
        output=args.output,
        game_class=args.game_class,
    )
    overlay_prefs = load_overlay_prefs()
    overlay = OverlayController(
        monitor=args.overlay_monitor,
        click_through=args.overlay_click_through,
        width=overlay_prefs["width"],
        height=overlay_prefs["height"],
        opacity=overlay_prefs["opacity"],
        offset=(overlay_prefs["offset_x"], overlay_prefs["offset_y"]),
        persist=save_overlay_prefs,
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
            args.dist,
            control,
            args.tracker_port,
            ui_port=port,
            overlay=overlay,
            collected=CollectedStore(),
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
    manager: HotkeyManager | None = None
    if server is not None and not args.no_hotkeys:
        # Zero-config global hotkeys: evdev/XRecord/Raw Input/portal/Hyprland
        # are picked automatically; no user config edits.
        def hotkey_trigger(action: str) -> None:
            dispatch_hotkey(server, action)

        manager = HotkeyManager(
            port=server.server_address[1],
            keys=load_hotkey_keys(),
            trigger=hotkey_trigger,
        )
        manager.start()
        server.hotkeys = manager
    previous_sigterm: Any = None
    if manager is not None and threading.current_thread() is threading.main_thread():
        previous_sigterm = signal.getsignal(signal.SIGTERM)

        def _on_sigterm(_signum: int, _frame: Any) -> None:
            # GTK/PyGObject swallows KeyboardInterrupt inside its main loop, so
            # clean up the things shared with the desktop directly and exit.
            # Without this the transient Hyprland binds outlive the app.
            if manager is not None:
                manager.stop()
            with contextlib.suppress(Exception):
                overlay.stop()
            with contextlib.suppress(Exception):
                control.shutdown()
            os._exit(0)

        signal.signal(signal.SIGTERM, _on_sigterm)
    try:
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
                print(f"jendela  : {detail} via {python}", flush=True)
                command = window_helper_command(python, script, url)
                return run_window_helper(
                    command, control, overlay, server, start_overlay=args.overlay
                )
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

        main_window = webview.create_window(
            APP_TITLE,
            url,
            width=1440,
            height=900,
            min_size=(980, 640),
            background_color="#041013",
        )
        bind_overlay_to_main_window(main_window, overlay)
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
    finally:
        if manager is not None:
            manager.stop()
        if previous_sigterm is not None:
            signal.signal(signal.SIGTERM, previous_sigterm)

if __name__ == "__main__":
    raise SystemExit(main())
