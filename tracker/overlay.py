"""Helpers for the optional always-on-top overlay window.

The overlay is a small frameless pywebview window showing the live HUD
coordinates over the game. Compositors/platforms differ in how "always on top"
and placement work:

* GTK sets ``keep_above`` for every compositor that honours it.
* Hyprland ignores keep-above for tiled/fullscreen windows, so the window is
  *pinned* through ``hyprctl`` (best effort; pinned windows float above the
  game and stay on all workspaces).
* X11 and Windows use the native window move/keep-above APIs (GTK/WinForms)
  with monitor geometry from XRandR or Win32 ``EnumDisplayMonitors``.
* Wayland compositors without a placement API keep their default placement;
  callers report that honestly instead of claiming the game monitor.

Nothing here touches the game window: it only places and pins our own window.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass

from .paths import system_env

#: Overlay window size (CSS pixels). Compact: status, coordinates, confidence.
OVERLAY_WIDTH = 360
OVERLAY_HEIGHT = 400
#: Gap from the monitor edge when the overlay is placed automatically.
OVERLAY_MARGIN = 24
#: Title used to find our window in the compositor's client list.
OVERLAY_TITLE = "Astral Atlas Overlay"


@dataclass(frozen=True)
class Rect:
    """Monitor rectangle in layout coordinates."""

    x: int
    y: int
    width: int
    height: int


def overlay_position(
    rect: Rect,
    width: int = OVERLAY_WIDTH,
    height: int = OVERLAY_HEIGHT,
    margin: int = OVERLAY_MARGIN,
) -> tuple[int, int]:
    """Top-right corner of ``rect``, inset by ``margin``.

    Keeps the overlay inside the monitor even when it is narrower than the
    overlay plus margins.
    """
    x = max(rect.x, rect.x + rect.width - width - margin)
    y = rect.y + margin
    return x, y


def resolve_overlay_bounds(
    screens: list[object],
    rect: Rect | None = None,
    width: int = OVERLAY_WIDTH,
    height: int = OVERLAY_HEIGHT,
) -> tuple[int, int, object | None]:
    """Window position relative to the pywebview ``Screen`` it belongs to.

    pywebview's GTK backend adds the screen origin to ``x``/``y``, so the
    overlay position computed from layout coordinates must be made relative to
    the chosen screen. Returns ``(x, y, screen)``; ``screen`` is ``None`` when
    the list is empty (caller falls back to pywebview's default placement).
    """
    if not screens:
        return 0, 0, None
    target = None
    base = rect
    if rect is not None:
        target = next(
            (
                screen
                for screen in screens
                if (
                    int(getattr(screen, "x", 0)),
                    int(getattr(screen, "y", 0)),
                    int(getattr(screen, "width", 0)),
                    int(getattr(screen, "height", 0)),
                )
                == (rect.x, rect.y, rect.width, rect.height)
            ),
            None,
        )
        if target is None:
            target = next(
                (
                    screen
                    for screen in screens
                    if int(getattr(screen, "x", 0)) <= rect.x < int(getattr(screen, "x", 0)) + int(getattr(screen, "width", 0))
                    and int(getattr(screen, "y", 0)) <= rect.y < int(getattr(screen, "y", 0)) + int(getattr(screen, "height", 0))
                ),
                None,
            )
    if target is None:
        target = screens[0]
    if base is None:
        base = Rect(
            int(getattr(target, "x", 0)),
            int(getattr(target, "y", 0)),
            int(getattr(target, "width", 0)),
            int(getattr(target, "height", 0)),
        )
    x, y = overlay_position(base, width, height)
    return x - int(getattr(target, "x", 0)), y - int(getattr(target, "y", 0)), target


def _hyprctl(args: list[str], timeout: float = 2.0) -> str | None:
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
            env=system_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def hyprland_monitors() -> list[dict]:
    """Parsed ``hyprctl monitors -j`` (empty when not on Hyprland)."""
    raw = _hyprctl(["monitors", "-j"])
    if not raw:
        return []
    try:
        monitors = json.loads(raw)
    except ValueError:
        return []
    return monitors if isinstance(monitors, list) else []


def _x11_session() -> bool:
    if not sys.platform.startswith("linux") or not os.environ.get("DISPLAY"):
        return False
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    return not (session == "wayland" or os.environ.get("WAYLAND_DISPLAY"))


_XRANDR_MONITOR_RE = re.compile(
    r"^\s*\d+:\s+([+*]*)(\S+)\s+(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)"
)


def parse_xrandr_monitors(output: str) -> list[dict]:
    """Parse ``xrandr --listmonitors`` text into monitor dicts."""
    monitors: list[dict] = []
    for line in output.splitlines():
        match = _XRANDR_MONITOR_RE.match(line)
        if not match:
            continue
        flags, monitor_name, width, height, x, y = match.groups()
        primary = "+" in flags
        monitors.append(
            {
                "name": monitor_name,
                "x": int(x),
                "y": int(y),
                "width": int(width),
                "height": int(height),
                "primary": primary,
                # ``*`` marks RandR's current output; ``+`` the primary one.
                "focused": "+" in flags or "*" in flags,
            }
        )
    if monitors and not any(m["focused"] for m in monitors):
        monitors[0]["focused"] = True
    return monitors


def _x11_monitors() -> list[dict]:
    """Monitors of a real X11 session via ``xrandr`` (RandR 1.5)."""
    if not _x11_session():
        return []
    binary = shutil.which("xrandr")
    if not binary:
        return []
    try:
        result = subprocess.run(
            [binary, "--listmonitors"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
            env=system_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    return parse_xrandr_monitors(result.stdout or "")


def _windows_monitors() -> list[dict]:
    """Monitors of a Windows session via ``EnumDisplayMonitors``."""
    if not sys.platform.startswith("win"):
        return []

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

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    monitors: list[dict] = []
    callback_type = ctypes.WINFUNCTYPE(  # type: ignore[attr-defined]
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(RECT),
        ctypes.c_void_p,
    )

    def callback(hmonitor, _hdc, _rect, _data):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            primary = bool(info.dwFlags & 1)
            monitors.append(
                {
                    "name": str(info.szDevice),
                    "x": int(info.rcMonitor.left),
                    "y": int(info.rcMonitor.top),
                    "width": int(info.rcMonitor.right - info.rcMonitor.left),
                    "height": int(info.rcMonitor.bottom - info.rcMonitor.top),
                    "primary": primary,
                    "focused": primary,
                }
            )
        return 1

    callback_ref = callback_type(callback)
    with contextlib.suppress(Exception):
        user32.EnumDisplayMonitors(0, 0, callback_ref, 0)
    if monitors and not any(m["focused"] for m in monitors):
        monitors[0]["focused"] = True
    return monitors


def platform_monitors() -> list[dict]:
    """Monitors of the current desktop (Hyprland, X11, Windows, else none)."""
    monitors = hyprland_monitors()
    if monitors:
        return monitors
    if sys.platform.startswith("win"):
        return _windows_monitors()
    if _x11_session():
        return _x11_monitors()
    return []


def enable_high_dpi() -> bool:
    """Make Windows report physical pixels for monitors/windows (once, early).

    Without this, a 125%/150% scaled display gives pywebview logical
    coordinates while capture (DXGI/mss) returns physical pixels. On other
    platforms this is a no-op.
    """
    if not sys.platform.startswith("win"):
        return False
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        # PER_MONITOR_AWARE_V2 = -4; falls back to system-aware (1).
        if hasattr(user32, "SetProcessDpiAwarenessContext") and user32.SetProcessDpiAwarenessContext(
            ctypes.c_void_p(-4)
        ):
            return True
        shcore = ctypes.windll.shcore  # type: ignore[attr-defined]
        if shcore.SetProcessDpiAwareness(2) == 0:
            return True
    except Exception:  # noqa: BLE001 - older Windows or API missing
        with contextlib.suppress(Exception):
            ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
            return True
    return False


def platform_monitor_source() -> str:
    """Human-readable name of the monitor backend active on this desktop."""
    if hyprland_monitors():
        return "Hyprland"
    if sys.platform.startswith("win"):
        return "Win32 EnumDisplayMonitors"
    if _x11_session():
        return "X11 XRandR"
    return "none"


def monitor_rect(name: str | None = None) -> Rect | None:
    """Geometry of monitor ``name``, the focused one, or the first monitor."""
    monitors = platform_monitors()
    if not monitors:
        return None
    selected = None
    if name:
        selected = next((m for m in monitors if m.get("name") == name), None)
    if selected is None:
        selected = next((m for m in monitors if m.get("focused")), None)
    if selected is None:
        selected = monitors[0]
    try:
        return Rect(
            x=int(selected.get("x", 0)),
            y=int(selected.get("y", 0)),
            width=int(selected.get("width", 0)),
            height=int(selected.get("height", 0)),
        )
    except (TypeError, ValueError):
        return None


def monitor_rects() -> list[Rect]:
    """Every detected monitor (Hyprland/X11/Win32) as a :class:`Rect`.

    The desktop shell's helper-window mode feeds this to the overlay controller
    as its screen list, so the overlay lands on the game's monitor without
    pywebview's ``screens`` API.
    """
    rects: list[Rect] = []
    for monitor in platform_monitors():
        try:
            rects.append(
                Rect(
                    x=int(monitor.get("x", 0)),
                    y=int(monitor.get("y", 0)),
                    width=int(monitor.get("width", 0)),
                    height=int(monitor.get("height", 0)),
                )
            )
        except (TypeError, ValueError):
            continue
    return rects


def monitor_name(name: str | None = None) -> str | None:
    """Name of the monitor that :func:`monitor_rect` would choose."""
    monitors = platform_monitors()
    if not monitors:
        return None
    selected = None
    if name:
        selected = next((m for m in monitors if m.get("name") == name), None)
    if selected is None:
        selected = next((m for m in monitors if m.get("focused")), None)
    if selected is None:
        selected = monitors[0]
    value = selected.get("name")
    return value if isinstance(value, str) and value else None


def _find_client(title: str, timeout: float = 2.0) -> dict | None:
    """Hyprland client entry (with ``address``) whose title matches ``title``."""
    raw = _hyprctl(["clients", "-j"], timeout=timeout)
    if not raw:
        return None
    try:
        clients = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(clients, list):
        return None
    return next(
        (
            client
            for client in clients
            if isinstance(client, dict) and client.get("title") == title
        ),
        None,
    )


def _hypr_lua_window(address: str) -> str:
    return (
        "local w; for _,x in ipairs(hl.get_windows()) do "
        f'if x.address=="{address}" then w=x end end; '
    )


def _hypr_result_ok(result: subprocess.CompletedProcess[str]) -> bool:
    """True only when a hyprctl dispatcher actually applied the request.

    The Lua scripts return ``"missing"`` when the window is not in
    ``hl.get_windows()`` yet (too early after GTK shows it); hyprctl still
    exits 0 for that, so checking the exit code alone made the placement retry
    loop stop before doing anything.
    """
    output = (result.stdout or "").strip().lower()
    return result.returncode == 0 and output == "ok"


def place_on_hyprland(
    x: int, y: int, title: str = OVERLAY_TITLE, timeout: float = 3.0
) -> bool:
    """Move our overlay window to layout coordinates ``(x, y)`` on Hyprland.

    Wayland does not let a client position its own toplevel window, so the
    initial ``x``/``y`` passed to pywebview is ignored and the compositor
    centers it instead. Hyprland 0.55+ exposes the move through the Lua
    dispatcher API; older versions accept the ``movewindowpixel`` dispatcher.
    Best effort: False when not on Hyprland or the window is not found yet.
    """
    binary = shutil.which("hyprctl")
    if not binary or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    client = _find_client(title, timeout=timeout)
    address = client.get("address") if client else None
    if not address:
        return False
    lua = (
        _hypr_lua_window(address)
        + 'if not w then return "missing" end; '
        + f"hl.dispatch(hl.dsp.window.move({{window=w, x={int(x)}, y={int(y)}}})); "
        + "return 'ok'"
    )
    commands = [
        [binary, "repl", lua],
        [binary, "dispatch", "movewindowpixel", f"exact {int(x)} {int(y)},address:{address}"],
    ]
    for command in commands:
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env=system_env(),
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if _hypr_result_ok(result):
            return True
    return False


def pin_on_hyprland(title: str = OVERLAY_TITLE, timeout: float = 3.0) -> bool:
    """Pin our overlay window on Hyprland so it floats above the game.

    Hyprland 0.55+ exposes a Lua dispatcher API; older versions use the plain
    ``dispatch pin`` command. Both are tried, and a failure is only a warning:
    the overlay still opens as a normal floating window.
    """
    binary = shutil.which("hyprctl")
    if not binary or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    client = _find_client(title, timeout=timeout)
    address = client.get("address") if client else None
    if not address:
        return False

    # Lua API (Hyprland 0.55+): pin the window object from hl.get_windows().
    # Hyprland only pins floating windows, so float first as well.
    lua = (
        _hypr_lua_window(address)
        + 'if not w then return "missing" end; '
        + "hl.dispatch(hl.dsp.window.float({window=w})); "
        + "hl.dispatch(hl.dsp.window.pin({window=w})); return 'ok'"
    )
    commands = [
        [binary, "repl", lua],
        [binary, "dispatch", "pin", f"address:{address}"],
    ]
    for command in commands:
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env=system_env(),
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if _hypr_result_ok(result):
            return True
    return False


def configure_on_hyprland(
    x: int,
    y: int,
    width: int = OVERLAY_WIDTH,
    height: int = OVERLAY_HEIGHT,
    title: str = OVERLAY_TITLE,
    timeout: float = 2.0,
) -> bool:
    """Float, size, position and pin the overlay window on Hyprland.

    Hyprland starts every new GTK window tiled regardless of GTK's requested
    size, and a tiled window ignores pixel moves and pins. Doing all four
    dispatches together (once the client is registered) gives the compact
    frameless overlay its intended 360x400 floating size at the target corner.
    """
    binary = shutil.which("hyprctl")
    if not binary or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    client = _find_client(title, timeout=timeout)
    address = client.get("address") if client else None
    if not address:
        return False
    lua = (
        _hypr_lua_window(address)
        + 'if not w then return "missing" end; '
        + "hl.dispatch(hl.dsp.window.float({window=w})); "
        + f"hl.dispatch(hl.dsp.window.resize({{window=w, x={int(width)}, y={int(height)}}})); "
        + f"hl.dispatch(hl.dsp.window.move({{window=w, x={int(x)}, y={int(y)}}})); "
        + "hl.dispatch(hl.dsp.window.pin({window=w})); "
        + "return 'ok'"
    )
    try:
        result = subprocess.run(
            [binary, "repl", lua],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=system_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if _hypr_result_ok(result):
        return True
    # Older Hyprland builds have no Lua dispatchers; try the legacy commands.
    applied = False
    legacy = [
        ["dispatch", "setfloating", f"address:{address}"],
        [
            "dispatch",
            "resizewindowpixel",
            f"exact {int(width)} {int(height)},address:{address}",
        ],
        ["dispatch", "movewindowpixel", f"exact {int(x)} {int(y)},address:{address}"],
        ["dispatch", "pin", f"address:{address}"],
    ]
    for args in legacy:
        try:
            result = subprocess.run(
                [binary, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env=system_env(),
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if _hypr_result_ok(result):
            applied = True
    return applied


def move_by_on_hyprland(
    dx: int, dy: int, title: str = OVERLAY_TITLE, timeout: float = 2.0
) -> bool:
    """Move the overlay by a delta on Hyprland.

    Wayland ignores ``window.move()`` from a client, so the border drag of a
    pywebview overlay is forwarded to the compositor instead.
    """
    client = _find_client(title, timeout=timeout)
    if not client:
        return False
    at = client.get("at")
    if not isinstance(at, (list, tuple)) or len(at) != 2:
        return False
    try:
        x = int(at[0]) + int(dx)
        y = int(at[1]) + int(dy)
    except (TypeError, ValueError):
        return False
    return place_on_hyprland(x, y, title, timeout=timeout)


def resize_on_hyprland(
    width: int, height: int, title: str = OVERLAY_TITLE, timeout: float = 2.0
) -> bool:
    """Resize the overlay on Hyprland while keeping its top-left corner.

    Hyprland re-centres a resized floating window; the second dispatcher moves
    it back so dragging the corner grip expands down/right from where it was.
    """
    binary = shutil.which("hyprctl")
    if not binary or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    client = _find_client(title, timeout=timeout)
    address = client.get("address") if client else None
    if not address:
        return False
    body = (
        f"hl.dispatch(hl.dsp.window.resize({{window=w, x={int(width)}, y={int(height)}}})); "
    )
    at = client.get("at") if client else None
    if isinstance(at, (list, tuple)) and len(at) == 2:
        with contextlib.suppress(TypeError, ValueError):
            body += (
                "hl.dispatch(hl.dsp.window.move("
                f"{{window=w, x={int(at[0])}, y={int(at[1])}}})); "
            )
    lua = (
        _hypr_lua_window(address)
        + 'if not w then return "missing" end; '
        + body
        + "return 'ok'"
    )
    try:
        result = subprocess.run(
            [binary, "repl", lua],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=system_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return _hypr_result_ok(result)


#: Win32 extended window styles used for click-through and opacity.
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_LWA_ALPHA = 0x00000002


def _win32_hwnd(native: object) -> int | None:
    """Extract a Win32 HWND from a pywebview/WinForms window object."""
    if native is None:
        return None
    for attr in ("Handle", "handle", "HWND", "hwnd"):
        value = getattr(native, attr, None)
        if value is None:
            continue
        if hasattr(value, "ToInt64"):
            try:
                return int(value.ToInt64())
            except Exception:  # noqa: BLE001
                continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _win32_user32() -> object | None:
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes

        return ctypes.windll.user32  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return None


def _win32_get_exstyle(user32: object, hwnd: int) -> int:
    import ctypes

    getter = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
    getter.argtypes = [ctypes.c_void_p, ctypes.c_int]
    getter.restype = ctypes.c_ssize_t
    return int(getter(hwnd, _GWL_EXSTYLE))


def _win32_set_exstyle(user32: object, hwnd: int, style: int) -> None:
    import ctypes

    setter = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
    setter.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    setter.restype = ctypes.c_ssize_t
    setter(hwnd, _GWL_EXSTYLE, style)


def pass_through(native: object, enabled: bool) -> bool:
    """Make the overlay window ignore (or accept) pointer input.

    Linux/GTK uses ``Gdk.Window.set_pass_through``; Windows toggles
    ``WS_EX_TRANSPARENT`` on a layered window. A frameless overlay also keeps
    its drag area: when click-through is on the user can still toggle it from
    the app window or a global hotkey.
    """
    if native is None:
        return False
    try:
        gdk_window = native.get_window()
    except Exception:  # noqa: BLE001 - native is a platform object
        gdk_window = None
    if gdk_window is not None and hasattr(gdk_window, "set_pass_through"):
        try:
            gdk_window.set_pass_through(bool(enabled))
            return True
        except Exception:  # noqa: BLE001 - compositor may reject the hint
            return False
    user32 = _win32_user32()
    hwnd = _win32_hwnd(native)
    if user32 is None or hwnd is None:
        return False
    try:
        style = _win32_get_exstyle(user32, hwnd)
        if enabled:
            style |= _WS_EX_LAYERED | _WS_EX_TRANSPARENT
        else:
            style &= ~_WS_EX_TRANSPARENT
        _win32_set_exstyle(user32, hwnd, style)
        if enabled:
            user32.SetLayeredWindowAttributes(hwnd, 0, 255, _LWA_ALPHA)
        return True
    except Exception:  # noqa: BLE001 - best effort per platform
        return False


def set_opacity(native: object, opacity: float) -> bool:
    """Set overlay window opacity (0.2..1.0) on GTK or Windows."""
    value = max(0.2, min(1.0, float(opacity)))
    if native is None:
        return False
    target = native
    getter = getattr(native, "get_toplevel", None)
    if callable(getter):
        try:
            target = getter() or native
        except Exception:  # noqa: BLE001
            target = native
    setter = getattr(target, "set_opacity", None)
    if callable(setter):
        try:
            setter(value)
            return True
        except Exception:  # noqa: BLE001
            pass
    user32 = _win32_user32()
    hwnd = _win32_hwnd(native)
    if user32 is None or hwnd is None:
        return False
    try:
        style = _win32_get_exstyle(user32, hwnd)
        _win32_set_exstyle(user32, hwnd, style | _WS_EX_LAYERED)
        alpha = max(0, min(255, round(value * 255)))
        user32.SetLayeredWindowAttributes(hwnd, 0, alpha, _LWA_ALPHA)
        return True
    except Exception:  # noqa: BLE001
        return False


__all__ = [
    "OVERLAY_HEIGHT",
    "OVERLAY_MARGIN",
    "OVERLAY_TITLE",
    "OVERLAY_WIDTH",
    "Rect",
    "enable_high_dpi",
    "configure_on_hyprland",
    "hyprland_monitors",
    "monitor_name",
    "monitor_rect",
    "monitor_rects",
    "move_by_on_hyprland",
    "overlay_position",
    "parse_xrandr_monitors",
    "pass_through",
    "pin_on_hyprland",
    "platform_monitor_source",
    "platform_monitors",
    "place_on_hyprland",
    "resolve_overlay_bounds",
    "resize_on_hyprland",
    "set_opacity",
]
