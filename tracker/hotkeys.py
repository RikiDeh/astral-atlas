"""Zero-config global hotkeys on Hyprland.

Users should not have to edit their compositor config just to use Astral
Atlas hotkeys. On Hyprland (0.55+, Lua config) the desktop shell registers
transient bindings at runtime through ``hyprctl eval`` and removes them again on
exit. Nothing is written to the user's configuration, and the binds are marked
``non_consuming`` so the game still receives the same key.

Older Hyprland versions without the Lua API fall back to ``hyprctl keyword
bindn`` / ``unbind``. Other compositors and Windows have no zero-config global
bind API here; the in-app hotkey keeps working and :func:`HotkeyManager.start`
simply registers nothing.

Each bind runs a tiny loopback POST to ``/api/hotkey/<action>``; the desktop
shell fans that out to the UI (quick-mark) or to the overlay controller
(show/hide, click-through).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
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

#: Prefix stored in the Hyprland bind description so our binds can be told
#: apart from the user's own bindings (and refreshed after a crash).
DESCRIPTION_PREFIX = "Astral Atlas:"

#: Hyprland modifier masks as reported by ``hyprctl binds -j``.
_MODMASK = {
    "SHIFT": 1,
    "CAPS": 2,
    "CTRL": 4,
    "CONTROL": 4,
    "ALT": 8,
    "MOD1": 8,
    "MOD2": 16,
    "MOD3": 32,
    "SUPER": 64,
    "MOD4": 64,
    "WIN": 64,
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
    key = parts[-1]
    modmask = 0
    for modifier in parts[:-1]:
        value = _MODMASK.get(modifier.upper())
        if value is None:
            return None
        modmask |= value
    return modmask, key.upper()


def notifier_command(action: str, port: int) -> str | None:
    """Shell command the compositor runs when the hotkey fires.

    Prefers ``curl`` (present on almost every desktop); falls back to the
    system ``python3``. Returns ``None`` when neither exists.
    """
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


class HotkeyManager:
    """Registers/removes runtime Hyprland binds for the desktop shell."""

    def __init__(
        self,
        port: int,
        *,
        keys: Mapping[str, str] | None = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.port = int(port)
        self.keys = dict(DEFAULT_KEYS if keys is None else keys)
        self._run = runner or subprocess.run
        self._bindings: list[HotkeyBinding] = []
        self._lua = False

    # -- compositor plumbing ------------------------------------------------
    def _hyprctl(self, args: list[str], timeout: float = 2.0) -> subprocess.CompletedProcess[str] | None:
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
        # Legacy dispatcher fallback: "ALT + Q" -> "ALT, Q".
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
            self._lua = True
            return True
        # Legacy Hyprland: bindn is the non-consuming flag.
        mods, _, key = spec.rpartition("+")
        combo = f"{mods.strip()}, {key.strip()}" if mods.strip() else key.strip()
        result = self._hyprctl(["keyword", "bindn", f"{combo}, exec, {command}"])
        return bool(result is not None and result.returncode == 0)

    # -- public API ---------------------------------------------------------
    def start(self) -> list[dict[str, object]]:
        """Register every configured bind; never raises."""
        self._bindings = []
        existing = self._existing_binds()
        if existing is None:
            return self.bindings()
        for action, spec in self.keys.items():
            binding = HotkeyBinding(action=action, key=spec)
            self._bindings.append(binding)
            conflict = _find_binds(existing, spec)
            if any(not _is_ours(bind) for bind in conflict):
                binding.note = "already bound by another program"
                continue
            if conflict:
                # Stale bind from a previous (crashed) Astral Atlas run.
                self._unbind(spec)
            command = notifier_command(action, self.port)
            if command is None:
                binding.note = "curl or python3 not found"
                continue
            if self._bind(spec, command, action):
                binding.registered = True
            else:
                binding.note = "hyprctl rejected the bind"
        return self.bindings()

    def stop(self) -> None:
        """Remove the binds registered by :meth:`start`."""
        for binding in self._bindings:
            if binding.registered:
                self._unbind(binding.key)
                binding.registered = False
        self._bindings = []

    def bindings(self) -> list[dict[str, object]]:
        return [binding.as_dict() for binding in self._bindings]


__all__ = [
    "ACTIONS",
    "DEFAULT_KEYS",
    "DESCRIPTION_PREFIX",
    "QUICK_MARK",
    "TOGGLE_CLICK_THROUGH",
    "TOGGLE_OVERLAY",
    "HotkeyBinding",
    "HotkeyManager",
    "notifier_command",
    "parse_spec",
]
