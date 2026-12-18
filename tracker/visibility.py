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
import shutil
import subprocess
from dataclasses import dataclass

#: Window classes that belong to the game (Proton/Wine and native builds).
DEFAULT_GAME_CLASSES = ("steam_app_", "wuthering", "client-win64")

#: Default query timeout; hyprctl answers in a few milliseconds when healthy.
QUERY_TIMEOUT = 2.0


@dataclass(frozen=True)
class Visibility:
    """Result of a visibility query."""

    visible: bool | None
    reason: str = ""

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
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        return json.loads(result.stdout)
    except ValueError:
        return None


def game_visible(
    classes: tuple[str, ...] = DEFAULT_GAME_CLASSES,
    timeout: float = QUERY_TIMEOUT,
) -> Visibility:
    """Whether a game window sits on an on-screen workspace (Hyprland)."""
    monitors = _hyprctl(["monitors"], timeout)
    clients = _hyprctl(["clients"], timeout)
    if not isinstance(monitors, list) or not isinstance(clients, list):
        return Visibility(None, "no hyprland")
    active: dict[int, int] = {}
    for monitor in monitors:
        if not isinstance(monitor, dict):
            continue
        workspace = monitor.get("activeWorkspace") or {}
        monitor_id = monitor.get("id")
        workspace_id = workspace.get("id")
        if isinstance(monitor_id, int) and isinstance(workspace_id, int):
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
            return Visibility(True, f"{name} on workspace {workspace_id}")
    return Visibility(False, "game not on an active workspace")
