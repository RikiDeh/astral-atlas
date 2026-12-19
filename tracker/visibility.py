"""Is the game window on a workspace that is currently on screen?

Wayland (and X11) capture only sees what the compositor is displaying, so
grabbing a hidden game window just yields whatever is on screen instead. The
tracker uses this check to skip capture entirely while the game is behind
another workspace: the dot keeps its last position (`PAUSED`) and the
compositor stays idle instead of copying frames nobody reads.

On Hyprland the answer comes from ``hyprctl`` (a cheap JSON query). On other
platforms, or when the compositor cannot be queried, the gate reports
``None`` ("unknown") so callers fall back to capturing unconditionally.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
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
    """Whether a game window sits on an on-screen workspace (Hyprland).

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


def _query(classes: tuple[str, ...], timeout: float) -> Visibility:
    monitors = _hyprctl(["monitors"], timeout)
    clients = _hyprctl(["clients"], timeout)
    if not isinstance(monitors, list) or not isinstance(clients, list):
        return Visibility(None, "no hyprland")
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
