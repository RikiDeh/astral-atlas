"""Is the game window on a workspace that is currently on screen?

Wayland (and X11) capture only sees what the compositor is displaying, so
grabbing a hidden game window just yields whatever is on screen instead. The
tracker uses this check to skip capture entirely while the game is behind
another workspace: the dot keeps its last position (`PAUSED`) and the
compositor stays idle instead of copying frames nobody reads.

Backends are chosen automatically per desktop: Hyprland (``hyprctl``),
X11 (EWMH ``_NET_CLIENT_LIST`` + XRandR monitor geometry), and Windows
(Win32 ``EnumWindows`` + ``GetMonitorInfoW``). On Wayland compositors without
a supported query API, or when the desktop cannot be queried, the gate reports
``None`` ("unknown") so callers fall back to capturing unconditionally.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import json
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass

from .paths import system_env

#: Window classes that belong to the game (Proton/Wine and native builds).
DEFAULT_GAME_CLASSES = ("steam_app_", "wuthering", "client-win64")
#: Comma-separated class tokens that replace ``DEFAULT_GAME_CLASSES``.
GAME_CLASSES_ENV = "WUWA_GAME_CLASSES"

#: Default query timeout; hyprctl answers in a few milliseconds when healthy.
QUERY_TIMEOUT = 2.0


@dataclass(frozen=True)
class Visibility:
    """Result of a visibility query."""

    visible: bool | None
    reason: str = ""
    #: Name of the monitor showing the game (Hyprland, e.g. ``HDMI-A-1``).
    monitor: str = ""

    def __bool__(self) -> bool:  # ``None`` means "unknown" -> treat as visible
        return self.visible is not False


def _hyprctl(args: list[str], timeout: float = QUERY_TIMEOUT) -> object | None:
    binary = shutil.which("hyprctl")
    if not binary:
        return None
    try:
        result = subprocess.run(
            [binary, *args, "-j"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=system_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        return json.loads(result.stdout)
    except ValueError:
        return None


def parse_game_classes(raw: str | None) -> tuple[str, ...]:
    """Parse comma-separated window-class tokens (blank falls back to default)."""
    if raw is None:
        return DEFAULT_GAME_CLASSES
    tokens = tuple(token.strip().lower() for token in raw.split(",") if token.strip())
    return tokens or DEFAULT_GAME_CLASSES


def resolve_game_classes(value: str | None = None) -> tuple[str, ...]:
    """Explicit ``--game-class`` wins over ``WUWA_GAME_CLASSES`` over defaults."""
    raw = value if value is not None else os.environ.get(GAME_CLASSES_ENV)
    return parse_game_classes(raw)


#: Visibility is polled every tracker frame; the compositor does not change
#: workspaces faster than a second, so a short cache keeps the two hyprctl
#: spawns (~9 ms each) out of the hot loop.
CACHE_SECONDS = 1.0
_cache: dict[str, object] = {"at": -1e9, "value": None, "classes": ()}


def clear_cache() -> None:
    """Drop the cached query (tests, or after a monitor change)."""
    _cache["at"] = -1e9
    _cache["value"] = None
    _cache["classes"] = ()


def game_visible(
    classes: tuple[str, ...] | None = None,
    timeout: float = QUERY_TIMEOUT,
    *,
    use_cache: bool = True,
) -> Visibility:
    """Whether a game window sits on an on-screen workspace.

    ``classes`` defaults to the configured ``WUWA_GAME_CLASSES`` override (or
    ``DEFAULT_GAME_CLASSES``); pass an explicit tuple from the CLI flag.
    """
    import time

    if classes is None:
        resolved = tuple(token.lower() for token in resolve_game_classes())
    else:
        resolved = tuple(
            str(token).strip().lower() for token in classes if str(token).strip()
        ) or DEFAULT_GAME_CLASSES
    now = time.monotonic()
    if (
        use_cache
        and _cache["classes"] == resolved
        and now - float(_cache["at"]) < CACHE_SECONDS
    ):
        cached = _cache["value"]
        if isinstance(cached, Visibility):
            return cached

    result = _query(resolved, timeout)
    _cache["at"] = now
    _cache["value"] = result
    _cache["classes"] = resolved
    return result


def _x11_session() -> bool:
    if not sys.platform.startswith("linux") or not os.environ.get("DISPLAY"):
        return False
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    return not (session == "wayland" or os.environ.get("WAYLAND_DISPLAY"))


def _query(classes: tuple[str, ...], timeout: float) -> Visibility:
    result = _query_hyprland(classes, timeout)
    if result is not None:
        return result
    if sys.platform.startswith("win"):
        return _query_windows(classes)
    if _x11_session():
        return _query_x11(classes)
    return Visibility(None, "no window query backend for this desktop")


def _query_hyprland(classes: tuple[str, ...], timeout: float) -> Visibility | None:
    """Hyprland query; ``None`` means Hyprland is not available here."""
    monitors = _hyprctl(["monitors"], timeout)
    clients = _hyprctl(["clients"], timeout)
    if not isinstance(monitors, list) or not isinstance(clients, list):
        return None
    active: dict[int, int] = {}
    monitor_names: dict[int, str] = {}
    for monitor in monitors:
        if not isinstance(monitor, dict):
            continue
        workspace = monitor.get("activeWorkspace") or {}
        monitor_id = monitor.get("id")
        workspace_id = workspace.get("id")
        name = monitor.get("name")
        if isinstance(monitor_id, int):
            if isinstance(name, str) and name:
                monitor_names[monitor_id] = name
            if isinstance(workspace_id, int):
                active[monitor_id] = workspace_id
    if not active:
        return Visibility(None, "no active workspace")

    for client in clients:
        if not isinstance(client, dict):
            continue
        name = str(client.get("class") or "").lower()
        if not any(token in name for token in classes):
            continue
        if client.get("hidden") or not client.get("mapped", True):
            continue
        workspace_id = (client.get("workspace") or {}).get("id")
        monitor_id = client.get("monitor")
        if isinstance(monitor_id, int) and active.get(monitor_id) == workspace_id:
            return Visibility(
                True,
                f"{name} on workspace {workspace_id}",
                monitor_names.get(monitor_id, ""),
            )
    return Visibility(False, "game not on an active workspace")


# ---------------------------------------------------------------------------
# Shared window-list evaluation (X11 / Windows) and platform backends
# ---------------------------------------------------------------------------


def _monitor_for_rect(
    x: int, y: int, width: int, height: int, monitors: list[dict]
) -> str:
    """Name of the monitor with the largest overlap with a window rect."""
    best_name = ""
    best_area = 0
    for monitor in monitors:
        try:
            mx = int(monitor.get("x", 0))
            my = int(monitor.get("y", 0))
            right = min(x + width, mx + int(monitor.get("width", 0)))
            bottom = min(y + height, my + int(monitor.get("height", 0)))
            left = max(x, mx)
            top = max(y, my)
            area = max(0, right - left) * max(0, bottom - top)
        except (TypeError, ValueError):
            continue
        if area > best_area:
            best_name = str(monitor.get("name") or "")
            best_area = area
    return best_name


def _visibility_from_windows(
    windows: list[dict], classes: tuple[str, ...], monitors: list[dict], platform: str
) -> Visibility:
    """Shared X11/Windows logic: match a game window and report visibility."""
    matched = False
    for window in windows:
        label = str(window.get("class_name") or "").lower()
        if not any(token in label for token in classes):
            continue
        matched = True
        if not window.get("visible", True) or window.get("hidden", False):
            continue
        try:
            x = int(window.get("x", 0))
            y = int(window.get("y", 0))
            width = int(window.get("width", 0))
            height = int(window.get("height", 0))
        except (TypeError, ValueError):
            x = y = width = height = 0
        monitor = str(window.get("monitor") or "") or _monitor_for_rect(
            x, y, width, height, monitors
        )
        return Visibility(True, f"{label} on {platform}", monitor)
    if matched:
        return Visibility(False, f"game window hidden or minimized ({platform})")
    # Unknown keeps capture running even if the class token is configured wrong.
    return Visibility(None, f"no game window on {platform}")


def _platform_monitors() -> list[dict]:
    with contextlib.suppress(Exception):
        from .overlay import platform_monitors

        return platform_monitors()
    return []


# -- X11 EWMH ---------------------------------------------------------------

# Xlib's default error handler exits the process on a BadWindow race (a window
# from ``_NET_CLIENT_LIST`` disappearing between queries). Queries install a
# no-op handler under this lock and flush errors with XSync before restoring.
_X11_ERROR_LOCK = threading.Lock()
_X11_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


class _XWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("border_width", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("visual", ctypes.c_void_p),
        ("root", ctypes.c_ulong),
        ("c_class", ctypes.c_int),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("map_installed", ctypes.c_int),
        ("map_state", ctypes.c_int),
        ("all_event_masks", ctypes.c_long),
        ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("screen", ctypes.c_void_p),
    ]


_X11_ACTIVE_DESKTOP = 0xFFFFFFFF


@_X11_ERROR_HANDLER
def _x11_ignore_error(_display: object, _event: object) -> int:
    return 0


def _x11_load() -> tuple[ctypes.CDLL, int, object] | None:
    name = ctypes.util.find_library("X11")
    if not name:
        return None
    try:
        x11 = ctypes.CDLL(name)
    except OSError:
        return None
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x11.XInternAtom.restype = ctypes.c_ulong
    x11.XGetWindowProperty.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_long,
        ctypes.c_long,
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)),
    ]
    x11.XGetWindowProperty.restype = ctypes.c_int
    x11.XFree.argtypes = [ctypes.c_void_p]
    x11.XGetGeometry.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint),
    ]
    x11.XGetGeometry.restype = ctypes.c_int
    x11.XTranslateCoordinates.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong),
    ]
    x11.XTranslateCoordinates.restype = ctypes.c_int
    x11.XGetWindowAttributes.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(_XWindowAttributes),
    ]
    x11.XGetWindowAttributes.restype = ctypes.c_int
    x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    x11.XSetErrorHandler.restype = ctypes.c_void_p
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XSync.restype = ctypes.c_int
    display = x11.XOpenDisplay(None)
    if not display:
        return None
    return x11, int(display), x11.XDefaultRootWindow(display)


def _x11_property(
    x11: ctypes.CDLL, display: int, window: int, name: str, max_items: int = 256
) -> tuple[int, int, bytes] | None:
    """Read a window property: ``(format, type_atom, raw_bytes)`` or None."""
    atom = x11.XInternAtom(display, name.encode(), 0)
    if not atom:
        return None
    actual_type = ctypes.c_ulong(0)
    actual_format = ctypes.c_int(0)
    nitems = ctypes.c_ulong(0)
    bytes_after = ctypes.c_ulong(0)
    prop = ctypes.POINTER(ctypes.c_ubyte)()
    status = x11.XGetWindowProperty(
        display,
        window,
        atom,
        0,
        max_items,
        0,
        0,
        ctypes.byref(actual_type),
        ctypes.byref(actual_format),
        ctypes.byref(nitems),
        ctypes.byref(bytes_after),
        ctypes.byref(prop),
    )
    if status != 0 or not prop:
        if prop:
            x11.XFree(prop)
        return None
    try:
        fmt = int(actual_format.value)
        count = int(nitems.value)
        # Xlib widens format-32 items to ``long`` in the returned buffer.
        item_size = ctypes.sizeof(ctypes.c_ulong) if fmt == 32 else max(1, fmt // 8)
        size = count * item_size
        raw = ctypes.string_at(prop, size) if size else b""
        return fmt, int(actual_type.value), raw
    finally:
        x11.XFree(prop)


def _x11_uints(raw: bytes) -> list[int]:
    count = len(raw) // ctypes.sizeof(ctypes.c_ulong)
    if count == 0:
        return []
    values = (ctypes.c_ulong * count).from_buffer_copy(raw[: count * ctypes.sizeof(ctypes.c_ulong)])
    return [int(value) for value in values]


def _query_x11(classes: tuple[str, ...]) -> Visibility:
    loaded = _x11_load()
    if loaded is None:
        return Visibility(None, "no X11 display")
    x11, display, root = loaded
    handler_pointer = ctypes.cast(_x11_ignore_error, ctypes.c_void_p)
    with _X11_ERROR_LOCK:
        previous_handler = x11.XSetErrorHandler(handler_pointer)
    try:
        clients_prop = _x11_property(x11, display, root, "_NET_CLIENT_LIST", 1024)
        if clients_prop is None or clients_prop[0] != 32:
            return Visibility(None, "no EWMH window list")
        windows = []
        current_prop = _x11_property(x11, display, root, "_NET_CURRENT_DESKTOP")
        current_desktop = _x11_uints(current_prop[2])[0] if current_prop and current_prop[2] else 0
        hidden_atom = x11.XInternAtom(display, b"_NET_WM_STATE_HIDDEN", 0)
        monitors = _platform_monitors()
        for window in _x11_uints(clients_prop[2]):
            class_prop = _x11_property(x11, display, window, "WM_CLASS")
            if class_prop is None:
                continue
            class_name = (
                class_prop[2].replace(b"\x00", b" ").decode("utf-8", "replace").strip()
            )
            attrs = _XWindowAttributes()
            if not x11.XGetWindowAttributes(display, window, ctypes.byref(attrs)):
                continue
            desktop_prop = _x11_property(x11, display, window, "_NET_WM_DESKTOP")
            desktop = _x11_uints(desktop_prop[2])[0] if desktop_prop and desktop_prop[2] else current_desktop
            state_prop = _x11_property(x11, display, window, "_NET_WM_STATE")
            states = set(_x11_uints(state_prop[2])) if state_prop else set()
            hidden = bool(hidden_atom and hidden_atom in states) or (
                desktop not in (current_desktop, _X11_ACTIVE_DESKTOP)
            )
            geo_root = ctypes.c_ulong(0)
            gx = ctypes.c_int(0)
            gy = ctypes.c_int(0)
            gw = ctypes.c_uint(0)
            gh = ctypes.c_uint(0)
            border = ctypes.c_uint(0)
            depth = ctypes.c_uint(0)
            width = height = 0
            abs_x = abs_y = 0
            if x11.XGetGeometry(
                display,
                window,
                ctypes.byref(geo_root),
                ctypes.byref(gx),
                ctypes.byref(gy),
                ctypes.byref(gw),
                ctypes.byref(gh),
                ctypes.byref(border),
                ctypes.byref(depth),
            ):
                width, height = int(gw.value), int(gh.value)
                dest_x = ctypes.c_int(0)
                dest_y = ctypes.c_int(0)
                child = ctypes.c_ulong(0)
                if x11.XTranslateCoordinates(
                    display,
                    window,
                    root,
                    0,
                    0,
                    ctypes.byref(dest_x),
                    ctypes.byref(dest_y),
                    ctypes.byref(child),
                ):
                    abs_x, abs_y = int(dest_x.value), int(dest_y.value)
            windows.append(
                {
                    "class_name": class_name,
                    "visible": attrs.map_state == 2,  # IsViewable
                    "hidden": hidden,
                    "x": abs_x,
                    "y": abs_y,
                    "width": width,
                    "height": height,
                }
            )
        return _visibility_from_windows(windows, classes, monitors, "X11")
    finally:
        with _X11_ERROR_LOCK:
            # Flush pending BadWindow replies while the no-op handler is active.
            with contextlib.suppress(Exception):
                x11.XSync(display, 0)
            with contextlib.suppress(Exception):
                x11.XSetErrorHandler(previous_handler)
        with contextlib.suppress(Exception):
            x11.XCloseDisplay(display)


# -- Windows Win32 ----------------------------------------------------------


def _windows_enumerate() -> list[dict] | None:
    if not sys.platform.startswith("win"):
        return None
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return None

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint),
            ("rcMonitor", RECT),
            ("rcWork", RECT),
            ("dwFlags", ctypes.c_uint),
            ("szDevice", ctypes.c_wchar * 32),
        ]

    windows: list[dict] = []
    callback_type = ctypes.WINFUNCTYPE(  # type: ignore[attr-defined]
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )

    def callback(hwnd, _lparam):
        with contextlib.suppress(Exception):
            if not user32.IsWindowVisible(hwnd):
                return 1
            class_buffer = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buffer, 256)
            title_buffer = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title_buffer, 512)
            class_name = f"{class_buffer.value} {title_buffer.value}".strip()
            if not class_name:
                return 1
            rect = RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return 1
            monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            info = MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(MONITORINFOEXW)
            monitor_name = ""
            if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                monitor_name = str(info.szDevice)
            windows.append(
                {
                    "class_name": class_name,
                    "visible": True,
                    "hidden": bool(user32.IsIconic(hwnd)),
                    "x": int(rect.left),
                    "y": int(rect.top),
                    "width": int(rect.right - rect.left),
                    "height": int(rect.bottom - rect.top),
                    "monitor": monitor_name,
                }
            )
        return 1

    callback_ref = callback_type(callback)
    with contextlib.suppress(Exception):
        user32.EnumWindows(callback_ref, 0)
    return windows


def _query_windows(classes: tuple[str, ...]) -> Visibility:
    windows = _windows_enumerate()
    if windows is None:
        return Visibility(None, "Win32 window enumeration failed")
    # Windows carries the monitor device name directly on each window.
    return _visibility_from_windows(windows, classes, [], "Windows")
