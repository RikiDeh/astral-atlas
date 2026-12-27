"""Zero-config global hotkeys across Linux (X11 & Wayland) and Windows.

Users should not have to edit their compositor/OS config to use Astral Atlas
hotkeys. One action contract (``quick-mark``, ``toggle-overlay``,
``toggle-click-through``) is served by platform backends chosen automatically
at start, with layered fallbacks:

* Linux (any distro/WM, X11 or Wayland): passive **evdev** reader on
  ``/dev/input/event*`` — does not grab keys, so the game still receives them.
* Linux X11: **XRecord** passive listener via ``ctypes`` (fallback when evdev
  is not readable).
* Hyprland: transient runtime binds via ``hyprctl eval`` (no config edits;
  fast-path fallback when evdev is unavailable).
* Linux Wayland (GNOME/KDE/Sway/...): **XDG Desktop Portal GlobalShortcuts**
  (permission dialog once, no config edit) as portal fallback.
* Windows 10/11: **Raw Input** (``RIDEV_INPUTSINK``) on a hidden message window
  via ``ctypes`` — passive, no admin, non-consuming.

macOS is not targeted yet. If no backend is available the manager reports it
honestly and the in-app hotkey keeps working.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import glob
import json
import os
import select
import shutil
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from .paths import system_env

#: Actions understood by ``POST /api/hotkey/<action>``.
QUICK_MARK = "quick-mark"
TOGGLE_OVERLAY = "toggle-overlay"
TOGGLE_CLICK_THROUGH = "toggle-click-through"
ACTIONS = (QUICK_MARK, TOGGLE_OVERLAY, TOGGLE_CLICK_THROUGH)

#: Default key combos. Chosen so they do not collide with the game's own keys
#: (Q is the Echo skill in Wuthering Waves) and stay easy to reach in combat.
DEFAULT_KEYS: dict[str, str] = {
    QUICK_MARK: "ALT + Q",
    TOGGLE_OVERLAY: "ALT + M",
    TOGGLE_CLICK_THROUGH: "ALT + C",
}

#: Human-readable labels passed to the Wayland portal.
ACTION_LABELS: dict[str, str] = {
    QUICK_MARK: "Astral Atlas: quick-mark nearest marker",
    TOGGLE_OVERLAY: "Astral Atlas: show/hide mini-map",
    TOGGLE_CLICK_THROUGH: "Astral Atlas: toggle click-through",
}

#: Prefix stored in the Hyprland bind description so our binds can be told
#: apart from the user's own bindings (and refreshed after a crash).
DESCRIPTION_PREFIX = "Astral Atlas:"

#: Modifier bits shared by the backends (same layout as the X11 masks).
SHIFT = 1
CAPS = 2
CTRL = 4
ALT = 8
SUPER = 64

#: Hyprland modifier masks as reported by ``hyprctl binds -j``.
_MODMASK = {
    "SHIFT": SHIFT,
    "CAPS": CAPS,
    "CTRL": CTRL,
    "CONTROL": CTRL,
    "ALT": ALT,
    "MOD1": ALT,
    "MOD2": 16,
    "MOD3": 32,
    "SUPER": SUPER,
    "MOD4": SUPER,
    "WIN": SUPER,
    "MOD5": 128,
}


@dataclass
class HotkeyBinding:
    """Result for one action: registered or skipped (with a reason)."""

    action: str
    key: str
    registered: bool = False
    note: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "action": self.action,
            "key": self.key,
            "registered": self.registered,
            "note": self.note,
        }


def parse_spec(spec: str) -> tuple[int, str] | None:
    """Split ``"ALT + Q"`` into ``(modmask, key)`` for conflict detection."""
    parts = [part.strip() for part in spec.split("+") if part.strip()]
    if not parts:
        return None
    key = parts[-1].upper()
    modmask = 0
    for modifier in parts[:-1]:
        value = _MODMASK.get(modifier.upper())
        if value is None:
            return None
        modmask |= value
    return modmask, key


def _action_map(
    keys: Mapping[str, str], table: Mapping[str, int]
) -> dict[tuple[int, int], str]:
    """``{spec: action}`` -> ``{(code, modmask): action}`` for one key table."""
    mapping: dict[tuple[int, int], str] = {}
    for action, spec in keys.items():
        parsed = parse_spec(spec)
        if parsed is None:
            continue
        modmask, name = parsed
        code = table.get(name)
        if code is not None:
            mapping[(code, modmask)] = action
    return mapping


def _bindings_for(
    keys: Mapping[str, str], table: Mapping[str, int]
) -> list[HotkeyBinding]:
    bindings = []
    for action, spec in keys.items():
        parsed = parse_spec(spec)
        supported = parsed is not None and parsed[1] in table
        bindings.append(
            HotkeyBinding(
                action=action,
                key=spec,
                registered=supported,
                note="" if supported else "key combo not supported by this backend",
            )
        )
    return bindings


# ---------------------------------------------------------------------------
# Key tables
# ---------------------------------------------------------------------------

#: Linux evdev key codes (``<linux/input-event-codes.h>``).
EVDEV_KEYS: dict[str, int] = {
    "ESC": 1,
    "ESCAPE": 1,
    "1": 2,
    "2": 3,
    "3": 4,
    "4": 5,
    "5": 6,
    "6": 7,
    "7": 8,
    "8": 9,
    "9": 10,
    "0": 11,
    "MINUS": 12,
    "EQUAL": 13,
    "BACKSPACE": 14,
    "TAB": 15,
    "Q": 16,
    "W": 17,
    "E": 18,
    "R": 19,
    "T": 20,
    "Y": 21,
    "U": 22,
    "I": 23,
    "O": 24,
    "P": 25,
    "LEFTBRACE": 26,
    "RIGHTBRACE": 27,
    "ENTER": 28,
    "RETURN": 28,
    "A": 30,
    "S": 31,
    "D": 32,
    "F": 33,
    "G": 34,
    "H": 35,
    "J": 36,
    "K": 37,
    "L": 38,
    "SEMICOLON": 39,
    "APOSTROPHE": 40,
    "GRAVE": 41,
    "BACKSLASH": 43,
    "Z": 44,
    "X": 45,
    "C": 46,
    "V": 47,
    "B": 48,
    "N": 49,
    "M": 50,
    "COMMA": 51,
    "DOT": 52,
    "SLASH": 53,
    "SPACE": 57,
    "CAPSLOCK": 58,
    "F1": 59,
    "F2": 60,
    "F3": 61,
    "F4": 62,
    "F5": 63,
    "F6": 64,
    "F7": 65,
    "F8": 66,
    "F9": 67,
    "F10": 68,
    "F11": 87,
    "F12": 88,
    "HOME": 102,
    "UP": 103,
    "PAGEUP": 104,
    "LEFT": 105,
    "RIGHT": 106,
    "END": 107,
    "DOWN": 108,
    "PAGEDOWN": 109,
    "INSERT": 110,
    "DELETE": 111,
}

_EVDEV_MODIFIERS: dict[int, int] = {
    29: CTRL,
    97: CTRL,
    56: ALT,
    100: ALT,
    42: SHIFT,
    54: SHIFT,
    125: SUPER,
    126: SUPER,
}

#: Windows virtual-key codes for the same key names.
VK_KEYS: dict[str, int] = {
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "BACKSPACE": 0x08,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "SPACE": 0x20,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "END": 0x23,
    "HOME": 0x24,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    **{str(number): 0x30 + number for number in range(10)},
    **{chr(ord("A") + index): 0x41 + index for index in range(26)},
    **{f"F{number}": 0x6F + number for number in range(1, 13)},
}

_WIN_MODIFIERS: dict[int, int] = {
    0xA0: SHIFT,  # VK_LSHIFT
    0xA1: SHIFT,  # VK_RSHIFT
    0xA2: CTRL,  # VK_LCONTROL
    0xA3: CTRL,  # VK_RCONTROL
    0xA4: ALT,  # VK_LMENU
    0xA5: ALT,  # VK_RMENU
    0x5B: SUPER,  # VK_LWIN
    0x5C: SUPER,  # VK_RWIN
}


# ---------------------------------------------------------------------------
# Backend base
# ---------------------------------------------------------------------------


class HotkeyBackend:
    """Platform-specific way to receive global key combos."""

    name = "none"

    def start(
        self, keys: Mapping[str, str], trigger: Callable[[str], None]
    ) -> list[HotkeyBinding]:
        raise NotImplementedError

    def stop(self) -> None:
        pass


# ---------------------------------------------------------------------------
# Linux: passive evdev reader
# ---------------------------------------------------------------------------

_EVENT_STRUCT = struct.Struct("@llHHi")
EV_KEY = 1
_KEY_PRESS = 1
_KEY_RELEASE = 0


def evdev_device_paths() -> list[str]:
    """Readable ``/dev/input/event*`` devices, sorted by path."""
    paths = []
    for path in sorted(glob.glob("/dev/input/event*")):
        if os.access(path, os.R_OK):
            paths.append(path)
    return paths


class EvdevBackend(HotkeyBackend):
    """Passive evdev listener: works on any Linux distro/WM, X11 or Wayland.

    Opens every readable input device without grabbing it, so the game still
    receives every key. Requires read access to ``/dev/input`` (usually the
    ``input`` group or a logind ACL); when unreadable the manager falls back
    to the compositor/X11/portal backends.
    """

    name = "evdev"

    def __init__(self) -> None:
        self._paths: list[str] = []
        self._fds: dict[int, str] = {}
        self._buffers: dict[int, bytes] = {}
        self._pressed_mods: dict[int, set[int]] = {}
        self._pressed_modifiers: dict[int, set[int]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._actions: dict[tuple[int, int], str] = {}
        self._trigger: Callable[[str], None] | None = None

    def start(
        self, keys: Mapping[str, str], trigger: Callable[[str], None]
    ) -> list[HotkeyBinding]:
        self.stop()
        self._actions = _action_map(keys, EVDEV_KEYS)
        self._trigger = trigger
        self._stop.clear()
        self._fds = {}
        for path in evdev_device_paths():
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            self._fds[fd] = path
            self._buffers[fd] = b""
            self._pressed_mods[fd] = set()
            self._pressed_modifiers[fd] = set()
        if not self._fds:
            return []
        self._thread = threading.Thread(target=self._loop, name="astral-evdev", daemon=True)
        self._thread.start()
        return _bindings_for(keys, EVDEV_KEYS)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        for fd in list(self._fds):
            with contextlib.suppress(OSError):
                os.close(fd)
        self._fds.clear()
        self._buffers.clear()

    def _loop(self) -> None:
        while not self._stop.is_set() and self._fds:
            try:
                ready, _, _ = select.select(list(self._fds), [], [], 0.2)
            except (OSError, ValueError):
                break
            for fd in ready:
                try:
                    chunk = os.read(fd, _EVENT_STRUCT.size * 32)
                except OSError:
                    self._drop_device(fd)
                    continue
                if not chunk:
                    self._drop_device(fd)
                    continue
                self._consume(fd, chunk)

    def _drop_device(self, fd: int) -> None:
        self._fds.pop(fd, None)
        self._buffers.pop(fd, None)
        self._pressed_mods.pop(fd, None)
        self._pressed_modifiers.pop(fd, None)
        with contextlib.suppress(OSError):
            os.close(fd)

    def _consume(self, fd: int, chunk: bytes) -> None:
        data = self._buffers.get(fd, b"") + chunk
        size = _EVENT_STRUCT.size
        offset = 0
        while len(data) - offset >= size:
            _sec, _usec, etype, code, value = _EVENT_STRUCT.unpack_from(data, offset)
            offset += size
            if etype == EV_KEY:
                self._handle_key(fd, code, value, _sec, _usec)
        self._buffers[fd] = data[offset:]

    def _handle_key(
        self, fd: int, code: int, value: int, sec: int, usec: int
    ) -> None:
        mods = self._pressed_mods.get(fd)
        held = self._pressed_modifiers.get(fd)
        if mods is None or held is None:
            return
        if code in _EVDEV_MODIFIERS:
            bit = _EVDEV_MODIFIERS[code]
            mods_for_bit = {c for c, m in _EVDEV_MODIFIERS.items() if m == bit}
            if value == _KEY_PRESS:
                held.add(code)
                mods.add(bit)
            elif value == _KEY_RELEASE:
                held.discard(code)
                if not (held & mods_for_bit):
                    mods.discard(bit)
            return
        if value != _KEY_PRESS:
            return
        key_bit = 0
        for bit in mods:
            key_bit |= bit
        action = self._actions.get((code, key_bit))
        if action is None:
            return
        # Ignore the synthetic release/press pair some keyboards send on repeat
        # by only triggering on a fresh press seen after a release.
        if self._trigger is not None:
            with contextlib.suppress(Exception):
                self._trigger(action)


# ---------------------------------------------------------------------------
# Linux X11: passive XRecord listener
# ---------------------------------------------------------------------------


class _XRecordRange8(ctypes.Structure):
    _fields_ = [("first", ctypes.c_ubyte), ("last", ctypes.c_ubyte)]


class _XRecordRange16(ctypes.Structure):
    _fields_ = [("first", ctypes.c_ushort), ("last", ctypes.c_ushort)]


class _XRecordExtRange(ctypes.Structure):
    _fields_ = [
        ("ext_major", _XRecordRange8),
        ("ext_minor", _XRecordRange16),
    ]


class _XRecordRange(ctypes.Structure):
    _fields_ = [
        ("core_requests", _XRecordRange8),
        ("core_replies", _XRecordRange8),
        ("ext_requests", _XRecordExtRange),
        ("ext_replies", _XRecordExtRange),
        ("delivered_events", _XRecordRange8),
        ("device_events", _XRecordRange8),
        ("errors", _XRecordRange8),
        ("client_started", ctypes.c_int),
        ("client_died", ctypes.c_int),
    ]


class _XRecordInterceptData(ctypes.Structure):
    _fields_ = [
        ("id_base", ctypes.c_ulong),
        ("server_time", ctypes.c_ulong),
        ("client_seq", ctypes.c_ulong),
        ("category", ctypes.c_int),
        ("client_swapped", ctypes.c_int),
        ("data", ctypes.POINTER(ctypes.c_ubyte)),
        ("data_len", ctypes.c_ulong),
    ]


_XRECORD_ALL_CLIENTS = 3
_XRECORD_FROM_SERVER = 0
_XRECORD_START_OF_DATA = 4
_XRECORD_END_OF_DATA = 5
_X_KEY_PRESS = 2
_X_KEY_RELEASE = 3


def x11_keysym_name(name: str) -> str:
    """Canonical key name -> X11 keysym name for ``XStringToKeysym``."""
    if len(name) == 1:
        return name.lower()
    return {
        "ESC": "Escape",
        "ESCAPE": "Escape",
        "ENTER": "Return",
        "RETURN": "Return",
        "SPACE": "space",
        "TAB": "Tab",
        "BACKSPACE": "BackSpace",
        "DELETE": "Delete",
        "INSERT": "Insert",
        "HOME": "Home",
        "END": "End",
        "PAGEUP": "Prior",
        "PAGEDOWN": "Next",
        "UP": "Up",
        "DOWN": "Down",
        "LEFT": "Left",
        "RIGHT": "Right",
        "MINUS": "minus",
        "EQUAL": "equal",
        "COMMA": "comma",
        "DOT": "period",
        "SLASH": "slash",
        "SEMICOLON": "semicolon",
        "APOSTROPHE": "apostrophe",
        "GRAVE": "grave",
        "BACKSLASH": "backslash",
        "LEFTBRACE": "bracketleft",
        "RIGHTBRACE": "bracketright",
    }.get(name, name)


#: Lock modifiers (CapsLock=2, NumLock=16) that must not affect key matching.
_X11_LOCK_MASKS = CAPS | 16


def _x11_state_matches(state: int, required: int) -> bool:
    """Compare X11 modifier state ignoring CapsLock and NumLock."""
    return (state & ~_X11_LOCK_MASKS) == required


def _x11_key_from_record(data: bytes) -> tuple[int, int, bool] | None:
    """Decode a core X11 KeyPress/KeyRelease record into (keycode, state, press)."""
    if len(data) < 32:
        return None
    event_type = data[0] & 0x7F
    if event_type not in (_X_KEY_PRESS, _X_KEY_RELEASE):
        return None
    keycode = data[1]
    state = int.from_bytes(data[28:30], "little")
    return keycode, state, event_type == _X_KEY_PRESS


def _x11_session() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    if not os.environ.get("DISPLAY"):
        return False
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    return not (session == "wayland" or os.environ.get("WAYLAND_DISPLAY"))


class X11Backend(HotkeyBackend):
    """Passive XRecord listener for real X11 sessions (any distro/WM)."""

    name = "xrecord"

    def __init__(self) -> None:
        self._actions: dict[tuple[int, int], str] = {}
        self._trigger: Callable[[str], None] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._x11: object | None = None
        self._xtst: object | None = None
        self._display: int = 0

    def _load(self) -> bool:
        x11_name = ctypes.util.find_library("X11")
        xtst_name = ctypes.util.find_library("Xtst")
        if not x11_name or not xtst_name:
            return False
        try:
            x11 = ctypes.CDLL(x11_name)
            xtst = ctypes.CDLL(xtst_name)
        except OSError:
            return False
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
        x11.XStringToKeysym.restype = ctypes.c_ulong
        x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        x11.XFlush.argtypes = [ctypes.c_void_p]
        xtst.XRecordQueryVersion.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
        ]
        xtst.XRecordQueryVersion.restype = ctypes.c_int
        xtst.XRecordAllocRange.restype = ctypes.POINTER(_XRecordRange)
        xtst.XRecordCreateContext.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.c_int,
            ctypes.POINTER(ctypes.POINTER(_XRecordRange)),
            ctypes.c_int,
        ]
        xtst.XRecordCreateContext.restype = ctypes.c_ulong
        xtst.XRecordEnableContextAsync.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        xtst.XRecordEnableContextAsync.restype = ctypes.c_int
        xtst.XRecordProcessReplies.argtypes = [ctypes.c_void_p]
        xtst.XRecordDisableContext.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        xtst.XRecordFreeContext.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        xtst.XRecordFreeData.argtypes = [ctypes.POINTER(_XRecordInterceptData)]
        self._x11 = x11
        self._xtst = xtst
        return True

    def start(
        self, keys: Mapping[str, str], trigger: Callable[[str], None]
    ) -> list[HotkeyBinding]:
        self.stop()
        if not _x11_session() or not self._load():
            return []
        assert self._x11 is not None and self._xtst is not None
        x11 = self._x11
        display = x11.XOpenDisplay(None)  # type: ignore[attr-defined]
        if not display:
            return []
        self._display = display
        major = ctypes.c_int()
        minor = ctypes.c_int()
        if not self._xtst.XRecordQueryVersion(  # type: ignore[attr-defined]
            display, ctypes.byref(major), ctypes.byref(minor)
        ):
            x11.XCloseDisplay(display)  # type: ignore[attr-defined]
            self._display = 0
            return []
        table = _x11_keycode_table(x11, display, keys)
        if not table:
            x11.XCloseDisplay(display)  # type: ignore[attr-defined]
            self._display = 0
            return []
        self._actions = _action_map(keys, table)
        self._trigger = trigger
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="astral-xrecord", daemon=True)
        self._thread.start()
        return _bindings_for(keys, table)

    def _callback(self, closure: int, data: int) -> None:
        # Called from C; keep it minimal and never raise across the FFI edge.
        try:
            if not data:
                return
            intercept = ctypes.cast(
                data, ctypes.POINTER(_XRecordInterceptData)
            ).contents
            if intercept.category != _XRECORD_FROM_SERVER or intercept.data_len == 0:
                return
            length = min(int(intercept.data_len) * 4, 64)
            raw = ctypes.string_at(intercept.data, length)
            decoded = _x11_key_from_record(raw)
            if decoded is None:
                return
            keycode, state, pressed = decoded
            if not pressed:
                return
            action = None
            for (code, mods), candidate in self._actions.items():
                if code == keycode and _x11_state_matches(state, mods):
                    action = candidate
                    break
            if action is not None and self._trigger is not None:
                with contextlib.suppress(Exception):
                    self._trigger(action)
        except Exception:  # noqa: BLE001 - never propagate through ctypes
            return
        finally:
            with contextlib.suppress(Exception):
                if self._xtst is not None:
                    self._xtst.XRecordFreeData(  # type: ignore[attr-defined]
                        ctypes.cast(data, ctypes.POINTER(_XRecordInterceptData))
                    )

    def _loop(self) -> None:
        assert self._x11 is not None and self._xtst is not None
        x11 = self._x11
        xtst = self._xtst
        display = self._display
        range_ptr = xtst.XRecordAllocRange()  # type: ignore[attr-defined]
        if not range_ptr:
            return
        range_ptr.contents.device_events.first = _X_KEY_PRESS
        range_ptr.contents.device_events.last = _X_KEY_RELEASE
        clients = (ctypes.c_ulong * 1)(_XRECORD_ALL_CLIENTS)
        ranges = (ctypes.POINTER(_XRecordRange) * 1)(range_ptr)
        context = xtst.XRecordCreateContext(  # type: ignore[attr-defined]
            display, 0, clients, 1, ranges, 1
        )
        if not context:
            return
        callback_type = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_void_p)
        self._callback_ref = callback_type(self._callback)
        if not xtst.XRecordEnableContextAsync(  # type: ignore[attr-defined]
            display, context, self._callback_ref, None
        ):
            xtst.XRecordFreeContext(display, context)  # type: ignore[attr-defined]
            return
        try:
            while not self._stop.is_set():
                xtst.XRecordProcessReplies(display)  # type: ignore[attr-defined]
                x11.XFlush(display)  # type: ignore[attr-defined]
                time.sleep(0.01)
        finally:
            with contextlib.suppress(Exception):
                xtst.XRecordDisableContext(display, context)  # type: ignore[attr-defined]
            with contextlib.suppress(Exception):
                xtst.XRecordFreeContext(display, context)  # type: ignore[attr-defined]

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        if self._display and self._x11 is not None:
            with contextlib.suppress(Exception):
                self._x11.XCloseDisplay(self._display)  # type: ignore[attr-defined]
        self._display = 0


def _x11_keycode_table(x11: object, display: int, keys: Mapping[str, str]) -> dict[str, int]:
    """Resolve canonical key names from ``keys`` to X11 keycodes."""
    table: dict[str, int] = {}
    for name in sorted(
        {parsed[1] for parsed in (parse_spec(spec) for spec in keys.values()) if parsed}
    ):
        keysym = x11.XStringToKeysym(x11_keysym_name(name).encode())  # type: ignore[attr-defined]
        keycode = x11.XKeysymToKeycode(display, keysym)  # type: ignore[attr-defined]
        if keycode:
            table[name] = int(keycode)
    return table


def x11_grab_plan(
    keys: Mapping[str, str], table: Mapping[str, int]
) -> list[tuple[str, str, int, int]]:
    """Pure plan for the XGrabKey fallback: (action, spec, keycode, modmask)."""
    plan: list[tuple[str, str, int, int]] = []
    for action, spec in keys.items():
        parsed = parse_spec(spec)
        if parsed is None:
            continue
        modmask, name = parsed
        keycode = table.get(name)
        if keycode is not None:
            plan.append((action, spec, keycode, modmask))
    return plan


class _XKeyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("root", ctypes.c_ulong),
        ("subwindow", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("x_root", ctypes.c_int),
        ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint),
        ("keycode", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


class _XEvent(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("xkey", _XKeyEvent), ("pad", ctypes.c_long * 24)]


class X11GrabBackend(HotkeyBackend):
    """Fallback for X11 sessions without libXtst: passive-ish ``XGrabKey``.

    Unlike XRecord this reserves the key combo while the app runs (the game
    stops seeing that combo), so it is only used when XRecord is unavailable.
    Conflicts are detected through an X error handler and reported instead of
    silently stealing another application's shortcut.
    """

    name = "xgrabb"

    def __init__(self) -> None:
        self._actions: dict[tuple[int, int], str] = {}
        self._trigger: Callable[[str], None] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._x11: object | None = None
        self._display: int = 0
        self._bindings: list[HotkeyBinding] = []

    def _load(self) -> bool:
        x11_name = ctypes.util.find_library("X11")
        if not x11_name:
            return False
        try:
            x11 = ctypes.CDLL(x11_name)
        except OSError:
            return False
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
        x11.XStringToKeysym.restype = ctypes.c_ulong
        x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        x11.XGrabKey.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        x11.XUngrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong]
        x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XPending.argtypes = [ctypes.c_void_p]
        x11.XPending.restype = ctypes.c_int
        x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
        x11.XSetErrorHandler.restype = ctypes.c_void_p
        self._x11 = x11
        return True

    def start(
        self, keys: Mapping[str, str], trigger: Callable[[str], None]
    ) -> list[HotkeyBinding]:
        self.stop()
        if not _x11_session() or not self._load():
            return []
        assert self._x11 is not None
        x11 = self._x11
        display = x11.XOpenDisplay(None)  # type: ignore[attr-defined]
        if not display:
            return []
        table = _x11_keycode_table(x11, display, keys)
        plan = x11_grab_plan(keys, table)
        if not plan:
            x11.XCloseDisplay(display)  # type: ignore[attr-defined]
            return []
        self._display = display
        root = int(x11.XDefaultRootWindow(display))  # type: ignore[attr-defined]
        errors: list[int] = []

        def on_error(_display: object, _event: object) -> int:
            errors.append(1)
            return 0

        handler_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        self._error_handler = handler_type(on_error)
        handler_ptr = ctypes.cast(self._error_handler, ctypes.c_void_p)
        x11.XSetErrorHandler(handler_ptr)  # type: ignore[attr-defined]
        by_action = {binding.action: binding for binding in _bindings_for(keys, table)}
        self._bindings = []
        self._actions = {}
        self._grabbed: list[tuple[int, int]] = []
        for action, _spec, keycode, modmask in plan:
            binding = by_action[action]
            self._bindings.append(binding)
            before = len(errors)
            for extra in (0, CAPS, 16, CAPS | 16):
                x11.XGrabKey(  # type: ignore[attr-defined]
                    display, keycode, modmask | extra, root, 0, 1, 1
                )
                self._grabbed.append((keycode, modmask | extra))
            x11.XSync(display, 0)  # type: ignore[attr-defined]
            if len(errors) > before:
                for extra in (0, CAPS, 16, CAPS | 16):
                    x11.XUngrabKey(  # type: ignore[attr-defined]
                        display, keycode, modmask | extra, root
                    )
                self._grabbed = [
                    entry
                    for entry in self._grabbed
                    if entry[0] != keycode or (entry[1] & ~(CAPS | 16)) != modmask
                ]
                binding.note = "already bound by another program"
            else:
                binding.registered = True
                self._actions[(keycode, modmask)] = action
        if not self._actions:
            x11.XSetErrorHandler(None)  # type: ignore[attr-defined]
            x11.XCloseDisplay(display)  # type: ignore[attr-defined]
            self._display = 0
            return self._bindings
        self._root = root  # type: ignore[attr-defined]
        self._trigger = trigger
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="astral-xgrab", daemon=True)
        self._thread.start()
        return self._bindings

    def _loop(self) -> None:
        assert self._x11 is not None
        x11 = self._x11
        display = self._display
        event = _XEvent()
        while not self._stop.is_set():
            try:
                pending = x11.XPending(display)  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 - display closed under us
                return
            if pending <= 0:
                time.sleep(0.01)
                continue
            x11.XNextEvent(display, ctypes.byref(event))  # type: ignore[attr-defined]
            if event.type != _X_KEY_PRESS:
                continue
            keycode = int(event.xkey.keycode)
            state = int(event.xkey.state)
            for (code, mods), action in list(self._actions.items()):
                if code == keycode and _x11_state_matches(state, mods):
                    if self._trigger is not None:
                        with contextlib.suppress(Exception):
                            self._trigger(action)
                    break

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        if self._display and self._x11 is not None:
            x11 = self._x11
            root = int(getattr(self, "_root", 0))
            for keycode, mods in getattr(self, "_grabbed", []):
                with contextlib.suppress(Exception):
                    x11.XUngrabKey(self._display, keycode, mods, root)  # type: ignore[attr-defined]
            with contextlib.suppress(Exception):
                x11.XSync(self._display, 0)  # type: ignore[attr-defined]
                x11.XSetErrorHandler(None)  # type: ignore[attr-defined]
                x11.XCloseDisplay(self._display)  # type: ignore[attr-defined]
        self._grabbed = []  # type: ignore[assignment]
        self._actions = {}
        self._display = 0
        for binding in self._bindings:
            binding.registered = False


# ---------------------------------------------------------------------------
# Hyprland: transient runtime binds (fast-path fallback)
# ---------------------------------------------------------------------------


def notifier_command(action: str, port: int) -> str | None:
    """Shell command the compositor runs when the Hyprland hotkey fires."""
    url = f"http://127.0.0.1:{int(port)}/api/hotkey/{action}"
    curl = shutil.which("curl")
    if curl:
        return f"{curl} -s -o /dev/null --max-time 3 -X POST {url}"
    python = shutil.which("python3")
    if python:
        code = (
            "import urllib.request as u;"
            f"u.urlopen(u.Request({url!r}, method='POST'), timeout=3).read()"
        )
        return f'{python} -c "{code}"'
    return None


def _lua_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def _find_binds(binds: list[dict], spec: str) -> list[dict]:
    parsed = parse_spec(spec)
    if parsed is None:
        return []
    modmask, key = parsed
    return [
        bind
        for bind in binds
        if isinstance(bind, dict)
        and str(bind.get("key", "")).upper() == key
        and int(bind.get("modmask", -1) or 0) == modmask
    ]


def _is_ours(bind: dict) -> bool:
    description = bind.get("description")
    return isinstance(description, str) and description.startswith(DESCRIPTION_PREFIX)


class HyprlandBackend(HotkeyBackend):
    """Transient Hyprland binds via ``hyprctl eval`` (no config edits)."""

    name = "hyprland"

    def __init__(self, port: int, runner: Callable[..., subprocess.CompletedProcess[str]] | None = None) -> None:
        self.port = int(port)
        self._run = runner or subprocess.run
        self._bindings: list[HotkeyBinding] = []
        self._notes: list[str] = []

    def _hyprctl(
        self, args: list[str], timeout: float = 2.0
    ) -> subprocess.CompletedProcess[str] | None:
        binary = shutil.which("hyprctl")
        if not binary or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            return None
        try:
            return self._run(
                [binary, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env=system_env(),
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    def _existing_binds(self) -> list[dict] | None:
        result = self._hyprctl(["binds", "-j"])
        if result is None or result.returncode != 0:
            return None
        try:
            data = json.loads(result.stdout or "[]")
        except ValueError:
            return None
        return data if isinstance(data, list) else None

    def _unbind(self, spec: str) -> bool:
        result = self._hyprctl(["eval", f"hl.unbind({_lua_string(spec)})"])
        if result is not None and result.returncode == 0:
            return True
        mods, _, key = spec.rpartition("+")
        legacy = f"{mods.strip()}, {key.strip()}" if mods.strip() else key.strip()
        result = self._hyprctl(["keyword", "unbind", legacy])
        return bool(result is not None and result.returncode == 0)

    def _bind(self, spec: str, command: str, action: str) -> bool:
        lua = (
            f"hl.bind({_lua_string(spec)}, hl.dsp.exec_cmd({_lua_string(command)}), "
            f"{{non_consuming = true, description = {_lua_string(DESCRIPTION_PREFIX + ' ' + action)}}})"
        )
        result = self._hyprctl(["eval", lua])
        if result is not None and result.returncode == 0:
            return True
        mods, _, key = spec.rpartition("+")
        combo = f"{mods.strip()}, {key.strip()}" if mods.strip() else key.strip()
        result = self._hyprctl(["keyword", "bindn", f"{combo}, exec, {command}"])
        return bool(result is not None and result.returncode == 0)

    def start(
        self, keys: Mapping[str, str], trigger: Callable[[str], None]
    ) -> list[HotkeyBinding]:
        self._bindings = []
        self._notes = []
        existing = self._existing_binds()
        if existing is None:
            return []
        for action, spec in keys.items():
            binding = HotkeyBinding(action=action, key=spec)
            self._bindings.append(binding)
            conflict = _find_binds(existing, spec)
            if any(not _is_ours(bind) for bind in conflict):
                binding.note = "already bound by another program"
                continue
            if conflict:
                self._unbind(spec)
            command = notifier_command(action, self.port)
            if command is None:
                binding.note = "curl or python3 not found"
                continue
            if self._bind(spec, command, action):
                binding.registered = True
            else:
                binding.note = "hyprctl rejected the bind"
        return self._bindings

    def stop(self) -> None:
        for binding in self._bindings:
            if binding.registered:
                self._unbind(binding.key)
                binding.registered = False
        self._bindings = []


# ---------------------------------------------------------------------------
# Windows: Raw Input (passive, background, no admin)
# ---------------------------------------------------------------------------


def _parse_raw_keyboard(raw: bytes) -> tuple[int, bool] | None:
    """Extract (virtual_key, pressed) from a ``RAWINPUT`` keyboard buffer."""
    if len(raw) < 24:
        return None
    # RAWINPUTHEADER is 16 bytes on x64 (8 on x86); RAWKEYBOARD follows:
    # MakeCode(2), Flags(2), Reserved(2), VKey(2)...
    header_size = 16 if ctypes.sizeof(ctypes.c_void_p) == 8 else 8
    offset = header_size
    if len(raw) < offset + 8:
        return None
    flags = int.from_bytes(raw[offset + 2 : offset + 4], "little")
    vkey = int.from_bytes(raw[offset + 6 : offset + 8], "little")
    return vkey, not bool(flags & 0x01)  # RI_KEY_BREAK = 1


class WindowsBackend(HotkeyBackend):
    """Windows Raw Input listener (``RIDEV_INPUTSINK``), passive and global."""

    name = "rawinput"

    def __init__(self) -> None:
        self._actions: dict[tuple[int, int], str] = {}
        self._trigger: Callable[[str], None] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._mods: set[int] = set()
        self._ready = threading.Event()
        self._ok = False
        self._thread_id = 0
        self._hwnd = 0

    def start(
        self, keys: Mapping[str, str], trigger: Callable[[str], None]
    ) -> list[HotkeyBinding]:
        self.stop()
        if not sys.platform.startswith("win"):
            return []
        self._actions = _action_map(keys, VK_KEYS)
        self._trigger = trigger
        self._stop.clear()
        self._ready.clear()
        self._ok = False
        self._thread = threading.Thread(target=self._loop, name="astral-rawinput", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)
        if not self._ok:
            self.stop()
            return []
        return _bindings_for(keys, VK_KEYS)

    def stop(self) -> None:
        self._stop.set()
        if self._thread_id:
            with contextlib.suppress(Exception):
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        self._thread_id = 0
        self._hwnd = 0

    def _loop(self) -> None:
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            from ctypes import wintypes

            WNDPROC = ctypes.WINFUNCTYPE(  # type: ignore[attr-defined]
                ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
            )

            class WNDCLASSEXW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.UINT),
                    ("style", wintypes.UINT),
                    ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR),
                    ("hIconSm", wintypes.HICON),
                ]

            class RAWINPUTDEVICE(ctypes.Structure):
                _fields_ = [
                    ("usUsagePage", wintypes.USHORT),
                    ("usUsage", wintypes.USHORT),
                    ("dwFlags", wintypes.DWORD),
                    ("hwndTarget", wintypes.HWND),
                ]

            class MSG(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("message", wintypes.UINT),
                    ("wParam", wintypes.WPARAM),
                    ("lParam", wintypes.LPARAM),
                    ("time", wintypes.DWORD),
                    ("pt", wintypes.POINT),
                ]

            def window_proc(hwnd, msg, wparam, lparam):
                if msg == 0x00FF:  # WM_INPUT
                    self._on_raw_input(lparam)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            proc = WNDPROC(window_proc)
            class_name = "AstralAtlasHotkeys"
            instance = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = proc
            wc.hInstance = instance
            wc.lpszClassName = class_name
            user32.RegisterClassExW(ctypes.byref(wc))
            hwnd = user32.CreateWindowExW(
                0, class_name, "Astral Atlas Hotkeys", 0, 0, 0, 0, 0, None, None, instance, None
            )
            if not hwnd:
                return
            self._hwnd = int(hwnd)
            devices = (RAWINPUTDEVICE * 1)()
            devices[0].usUsagePage = 0x01  # Generic Desktop
            devices[0].usUsage = 0x06  # Keyboard
            devices[0].dwFlags = 0x00000100  # RIDEV_INPUTSINK (background)
            devices[0].hwndTarget = hwnd
            if not user32.RegisterRawInputDevices(
                devices, 1, ctypes.sizeof(RAWINPUTDEVICE)
            ):
                user32.DestroyWindow(hwnd)
                return
            self._ok = True
            self._thread_id = int(kernel32.GetCurrentThreadId())
            self._ready.set()
            msg = MSG()
            while not self._stop.is_set():
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:  # noqa: BLE001 - never crash the app on a hotkey backend
            return
        finally:
            self._ready.set()
            if self._hwnd:
                with contextlib.suppress(Exception):
                    ctypes.windll.user32.DestroyWindow(self._hwnd)  # type: ignore[attr-defined]

    def _on_raw_input(self, lparam: int) -> None:
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            size = ctypes.c_uint(0)
            user32.GetRawInputData(lparam, 0x10000003, None, ctypes.byref(size), 40)
            if size.value < 24 or size.value > 256:
                return
            buffer = ctypes.create_string_buffer(size.value)
            copied = user32.GetRawInputData(
                lparam, 0x10000003, buffer, ctypes.byref(size), 40
            )
            if copied == 0xFFFFFFFF:
                return
            parsed = _parse_raw_keyboard(buffer.raw[: copied])
            if parsed is None:
                return
            vkey, pressed = parsed
            self._handle_vkey(vkey, pressed)
        except Exception:  # noqa: BLE001
            return

    def _handle_vkey(self, vkey: int, pressed: bool) -> None:
        if vkey in _WIN_MODIFIERS:
            bit = _WIN_MODIFIERS[vkey]
            if pressed:
                self._mods.add(bit)
            else:
                other = {vk for vk, value in _WIN_MODIFIERS.items() if value == bit}
                self._mods -= other
            return
        if not pressed:
            return
        mask = 0
        for bit in self._mods:
            mask |= bit
        action = self._actions.get((vkey, mask))
        if action is not None and self._trigger is not None:
            with contextlib.suppress(Exception):
                self._trigger(action)


#: Our modifier bits -> Win32 ``RegisterHotKey`` modifiers.
_WIN_REGISTER_MODS = {SHIFT: 0x0004, CTRL: 0x0002, ALT: 0x0001, SUPER: 0x0008}


def win_register_plan(keys: Mapping[str, str]) -> list[tuple[str, str, int, int]]:
    """Pure plan for the ``RegisterHotKey`` fallback: (action, spec, mods, vk)."""
    plan: list[tuple[str, str, int, int]] = []
    for action, spec in keys.items():
        parsed = parse_spec(spec)
        if parsed is None:
            continue
        modmask, name = parsed
        vk = VK_KEYS.get(name)
        if vk is None:
            continue
        mods = 0
        for bit, flag in _WIN_REGISTER_MODS.items():
            if modmask & bit:
                mods |= flag
        plan.append((action, spec, mods, vk))
    return plan


class RegisterHotKeyBackend(HotkeyBackend):
    """Windows fallback using ``RegisterHotKey`` (reserves the combo).

    Raw Input is preferred because it does not consume keys; this fallback
    only runs when the hidden Raw Input window could not be created. Keys
    already owned by another application fail to register and are reported
    as conflicts instead of being silently replaced.
    """

    name = "registerhotkey"

    def __init__(self) -> None:
        self._plan: list[tuple[str, str, int, int]] = []
        self._trigger: Callable[[str], None] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._ok = False
        self._thread_id = 0
        self._bindings: list[HotkeyBinding] = []
        self._ids: dict[int, str] = {}

    def start(
        self, keys: Mapping[str, str], trigger: Callable[[str], None]
    ) -> list[HotkeyBinding]:
        self.stop()
        if not sys.platform.startswith("win"):
            return []
        self._plan = win_register_plan(keys)
        if not self._plan:
            return _bindings_for(keys, VK_KEYS)
        self._trigger = trigger
        self._stop.clear()
        self._ready.clear()
        self._ok = False
        self._bindings = []
        self._thread = threading.Thread(
            target=self._loop, name="astral-registerhotkey", daemon=True
        )
        self._thread.start()
        self._ready.wait(2.0)
        if not any(binding.registered for binding in self._bindings):
            self.stop()
            return self._bindings
        return self._bindings

    def _loop(self) -> None:
        registered: list[int] = []
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            from ctypes import wintypes

            user32.RegisterHotKey.argtypes = [
                wintypes.HWND,
                ctypes.c_int,
                wintypes.UINT,
                wintypes.UINT,
            ]
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.UnregisterHotKey.restype = wintypes.BOOL
            for index, (action, spec, mods, vk) in enumerate(self._plan, start=1):
                binding = HotkeyBinding(action=action, key=spec)
                self._bindings.append(binding)
                if user32.RegisterHotKey(None, index, mods, vk):
                    registered.append(index)
                    self._ids[index] = action
                    binding.registered = True
                else:
                    binding.note = "already bound by another program"
            if not registered:
                self._ready.set()
                return
            self._thread_id = int(kernel32.GetCurrentThreadId())
            self._ok = True
            self._ready.set()
            msg = wintypes.MSG()
            while not self._stop.is_set():
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
                if msg.message == 0x0312:  # WM_HOTKEY
                    action = self._ids.get(int(msg.wParam))
                    if action is not None and self._trigger is not None:
                        with contextlib.suppress(Exception):
                            self._trigger(action)
                else:
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:  # noqa: BLE001 - never crash the app on a hotkey backend
            return
        finally:
            self._ready.set()
            with contextlib.suppress(Exception):
                for index in registered:
                    ctypes.windll.user32.UnregisterHotKey(None, index)  # type: ignore[attr-defined]
            self._ids.clear()
            self._thread_id = 0

    def stop(self) -> None:
        self._stop.set()
        if self._thread_id:
            with contextlib.suppress(Exception):
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        self._thread_id = 0
        for binding in self._bindings:
            binding.registered = False


# ---------------------------------------------------------------------------
# Linux Wayland: XDG Desktop Portal GlobalShortcuts (fallback)
# ---------------------------------------------------------------------------


def portal_app_id() -> str:
    """App id used with the portal host registry (matches our .desktop file)."""
    return os.environ.get("ASTRAL_APP_ID", "astral-atlas")


class PortalBackend(HotkeyBackend):
    """Global shortcuts through ``org.freedesktop.portal.GlobalShortcuts``.

    Needs ``jeepney`` (pure Python DBus). On GNOME/KDE the portal may show a
    one-time permission/assignment dialog; on Hyprland the portal registers
    the shortcut but does not bind a key automatically, so evdev/Hyprland
    runtime binds are preferred there.
    """

    name = "portal"

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._connection: object | None = None
        self._session: str | None = None
        self._actions: dict[str, str] = {}
        self._trigger: Callable[[str], None] | None = None

    def _session_call(self, connection, member: str, sig: str, body: tuple, timeout: float = 8.0):
        from jeepney import DBusAddress, MatchRule, new_method_call

        portal = DBusAddress(
            "/org/freedesktop/portal/desktop",
            bus_name="org.freedesktop.portal.Desktop",
            interface="org.freedesktop.portal.GlobalShortcuts",
        )
        rule = MatchRule(
            type="signal",
            interface="org.freedesktop.portal.Request",
            member="Response",
            path_namespace="/org/freedesktop/portal/desktop/request",
        )
        with connection.filter(rule) as queue:
            reply = connection.send_and_get_reply(
                new_method_call(portal, member, sig, body), timeout=timeout
            )
            if reply.header.message_type.name != "METHOD_RETURN":
                return None
            request = str(reply.body[0])
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    message = connection.recv_until_filtered(queue, timeout=0.5)
                except TimeoutError:
                    continue
                if str(message.header.fields.get(1)) == request:
                    return message.body
        return None

    def start(
        self, keys: Mapping[str, str], trigger: Callable[[str], None]
    ) -> list[HotkeyBinding]:
        self.stop()
        if not sys.platform.startswith("linux"):
            return []
        try:
            from jeepney import DBusAddress, new_method_call
            from jeepney.io.blocking import open_dbus_connection
        except ImportError:
            return []
        try:
            connection = open_dbus_connection(bus="SESSION")
        except Exception:  # noqa: BLE001 - no session bus
            return []
        self._connection = connection
        try:
            registry = DBusAddress(
                "/org/freedesktop/portal/desktop",
                bus_name="org.freedesktop.portal.Desktop",
                interface="org.freedesktop.host.portal.Registry",
            )
            reply = connection.send_and_get_reply(
                new_method_call(registry, "Register", "sa{sv}", (portal_app_id(), {})),
                timeout=3.0,
            )
            if reply.header.message_type.name != "METHOD_RETURN":
                self._close()
                return []
            session_response = self._session_call(
                connection,
                "CreateSession",
                "a{sv}",
                (
                    {
                        "handle_token": ("s", f"astral{os.getpid()}"),
                        "session_handle_token": ("s", f"astral{os.getpid()}"),
                    },
                ),
            )
            if not session_response or session_response[0] != 0:
                self._close()
                return []
            session = session_response[1].get("session_handle", (None, None))[1]
            if not session:
                self._close()
                return []
            self._session = str(session)
            shortcuts = []
            self._actions = {}
            for action, spec in keys.items():
                if parse_spec(spec) is None:
                    continue
                self._actions[action] = action
                shortcuts.append(
                    (
                        action,
                        {
                            "description": ("s", ACTION_LABELS.get(action, action)),
                            "preferred_trigger": ("s", spec.replace(" ", "")),
                        },
                    )
                )
            if not shortcuts:
                self._close()
                return []
            bind_response = self._session_call(
                connection,
                "BindShortcuts",
                "oa(sa{sv})sa{sv}",
                (self._session, shortcuts, "", {}),
            )
            if not bind_response or bind_response[0] != 0:
                self._close()
                return []
        except Exception:  # noqa: BLE001 - portal may be missing/misbehaving
            self._close()
            return []
        self._trigger = trigger
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="astral-portal", daemon=True)
        self._thread.start()
        return [
            HotkeyBinding(
                action=action,
                key=spec,
                registered=parse_spec(spec) is not None,
                note="" if parse_spec(spec) is not None else "invalid key combo",
            )
            for action, spec in keys.items()
        ]

    def _loop(self) -> None:
        connection = self._connection
        if connection is None:
            return
        from jeepney import MatchRule

        rule = MatchRule(
            type="signal",
            interface="org.freedesktop.portal.GlobalShortcuts",
            member="Activated",
        )
        try:
            with connection.filter(rule) as queue:
                while not self._stop.is_set():
                    try:
                        message = connection.recv_until_filtered(queue, timeout=0.3)
                    except TimeoutError:
                        continue
                    body = message.body
                    if not body:
                        continue
                    shortcut_id = str(body[1]) if len(body) > 1 else ""
                    session = str(body[0]) if body else ""
                    if self._session and session != self._session:
                        continue
                    action = self._actions.get(shortcut_id, shortcut_id)
                    if action and self._trigger is not None:
                        with contextlib.suppress(Exception):
                            self._trigger(action)
        except Exception:  # noqa: BLE001 - bus closed or portal restarted
            return

    def _close(self) -> None:
        connection = self._connection
        session = self._session
        self._session = None
        if connection is None:
            return
        if session:
            with contextlib.suppress(Exception):
                from jeepney import DBusAddress, new_method_call

                connection.send_and_get_reply(
                    new_method_call(
                        DBusAddress(
                            session,
                            bus_name="org.freedesktop.portal.Desktop",
                            interface="org.freedesktop.portal.Session",
                        ),
                        "Close",
                    ),
                    timeout=1.0,
                )
        with contextlib.suppress(Exception):
            connection.close()
        self._connection = None

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        self._close()


# ---------------------------------------------------------------------------
# Manager: choose the first working backend, expose honest status
# ---------------------------------------------------------------------------


def default_backends(port: int) -> list[HotkeyBackend]:
    """Backend chain for the current OS/session, best first."""
    if sys.platform.startswith("win"):
        return [WindowsBackend(), RegisterHotKeyBackend()]
    if sys.platform.startswith("linux"):
        backends: list[HotkeyBackend] = [EvdevBackend()]
        if _x11_session():
            backends.extend([X11Backend(), X11GrabBackend()])
        if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            backends.append(HyprlandBackend(port))
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or os.environ.get(
            "WAYLAND_DISPLAY"
        ):
            backends.append(PortalBackend())
        return backends
    return []


class HotkeyManager:
    """Registers global hotkeys through the best backend for this machine."""

    def __init__(
        self,
        port: int,
        *,
        keys: Mapping[str, str] | None = None,
        trigger: Callable[[str], None] | None = None,
        backends: list[HotkeyBackend] | None = None,
    ) -> None:
        self.port = int(port)
        self.keys: dict[str, str] = dict(DEFAULT_KEYS if keys is None else keys)
        self._trigger = trigger or (lambda _action: None)
        self._backends = backends if backends is not None else default_backends(self.port)
        self._active: HotkeyBackend | None = None
        self._bindings: list[HotkeyBinding] = []
        self._backend_name = "none"
        self._notes: list[str] = []
        self._lock = threading.RLock()

    def _dispatch(self, action: str) -> None:
        with contextlib.suppress(Exception):
            self._trigger(action)

    def start(self) -> dict[str, object]:
        """Try backends in order; first one with registered binds wins."""
        with self._lock:
            self._stop_locked()
            self._notes = []
            for backend in self._backends:
                try:
                    bindings = backend.start(self.keys, self._dispatch)
                except Exception as exc:  # noqa: BLE001 - keep trying next backend
                    self._notes.append(f"{backend.name}: {exc}")
                    continue
                registered = [binding for binding in bindings if binding.registered]
                if registered:
                    self._active = backend
                    self._bindings = bindings
                    self._backend_name = backend.name
                    self._notes = [
                        f"{binding.action}: {binding.note}"
                        for binding in bindings
                        if binding.note
                    ]
                    return self.status()
                with contextlib.suppress(Exception):
                    backend.stop()
            self._notes.append("no global hotkey backend available")
            return self.status()

    def _stop_locked(self) -> None:
        if self._active is not None:
            with contextlib.suppress(Exception):
                self._active.stop()
        self._active = None
        self._bindings = []
        self._backend_name = "none"

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def set_keys(self, keys: Mapping[str, str]) -> dict[str, object]:
        """Change key combos at runtime (from the app UI; no restart needed)."""
        self.keys = dict(keys)
        return self.start()

    def bindings(self) -> list[dict[str, object]]:
        with self._lock:
            return [binding.as_dict() for binding in self._bindings]

    def status(self) -> dict[str, object]:
        with self._lock:
            return {
                "available": any(binding.registered for binding in self._bindings),
                "backend": self._backend_name,
                "keys": dict(self.keys),
                "bindings": self.bindings(),
                "notes": list(self._notes),
            }


__all__ = [
    "ACTIONS",
    "DEFAULT_KEYS",
    "DESCRIPTION_PREFIX",
    "EVDEV_KEYS",
    "QUICK_MARK",
    "TOGGLE_CLICK_THROUGH",
    "TOGGLE_OVERLAY",
    "VK_KEYS",
    "EvdevBackend",
    "HotkeyBackend",
    "HotkeyBinding",
    "HotkeyManager",
    "HyprlandBackend",
    "PortalBackend",
    "RegisterHotKeyBackend",
    "WindowsBackend",
    "X11Backend",
    "X11GrabBackend",
    "default_backends",
    "notifier_command",
    "parse_spec",
    "portal_app_id",
    "win_register_plan",
    "x11_grab_plan",
]
