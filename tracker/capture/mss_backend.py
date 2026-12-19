"""Cross-platform capture via ``mss`` (X11, Windows, macOS).

On Wayland, ``mss`` usually captures a black screen through XWayland, which
is why the registry prefers ``grim`` there. Use ``mss`` on X11 and as the
portable Windows fallback.

``--output`` selects a monitor by name (X11 ``output`` such as ``eDP-1``,
Windows monitor ``name``). Without a match the primary monitor is used, so a
single-monitor setup behaves exactly as before.
"""

from __future__ import annotations

import importlib.util
import sys
from contextlib import suppress
from typing import Any

import cv2
import numpy as np

from ..geometry import Region, Size
from .base import CaptureBackend, CaptureError, CaptureFrame, timestamp


def _monitor_names(monitor: dict[str, Any]) -> tuple[str, ...]:
    """Candidate names a user could pass as ``--output`` for a monitor."""
    names: list[str] = []
    for key in ("output", "name", "unique_id"):
        value = monitor.get(key)
        if isinstance(value, str) and value.strip():
            names.append(value.strip())
    return tuple(names)


def select_monitor(
    monitors: list[dict[str, Any]], requested: str | None
) -> dict[str, Any] | None:
    """Pick the monitor matching ``requested`` (exact, then substring).

    ``monitors[0]`` is the virtual "all monitors" rectangle in mss, so only
    the entries after it are real displays. Falls back to the primary monitor
    and finally to the first display.
    """
    candidates = [monitor for monitor in monitors[1:] if isinstance(monitor, dict)]
    if not candidates:
        return None
    if requested:
        needle = requested.strip().lower()
        for monitor in candidates:
            if any(name.lower() == needle for name in _monitor_names(monitor)):
                return monitor
        for monitor in candidates:
            if any(needle in name.lower() for name in _monitor_names(monitor)):
                return monitor
    for monitor in candidates:
        if monitor.get("is_primary"):
            return monitor
    return candidates[0]


def _same_monitor(left: dict[str, Any] | None, right: dict[str, Any] | None) -> bool:
    if left is None or right is None:
        return left is right
    keys = ("left", "top", "width", "height")
    return all(int(left.get(key, 0)) == int(right.get(key, 0)) for key in keys)


class MssBackend(CaptureBackend):
    name = "mss"
    supports_region = True

    def __init__(self, output: str | None = None) -> None:
        super().__init__()
        self.requested_output = output
        self._sct: Any | None = None
        self._monitor: dict[str, Any] | None = None

    @classmethod
    def is_available(cls) -> bool:
        return importlib.util.find_spec("mss") is not None

    def start(self) -> None:
        if self._started:
            return
        try:
            import mss
        except ImportError as exc:  # pragma: no cover - depends on install
            raise CaptureError("mss is not installed; pip install mss") from exc
        try:
            # mss >= 10 exposes MSS(); mss.mss() is the deprecated alias.
            factory = getattr(mss, "MSS", None) or mss.mss
            self._sct = factory()
            monitors = self._sct.monitors
            if len(monitors) < 2:
                raise CaptureError("mss did not report a primary monitor")
            monitor = select_monitor(monitors, self.requested_output)
            if monitor is None:
                raise CaptureError("mss did not report a usable monitor")
            self._monitor = monitor
            self._screen_size = Size(
                width=int(monitor["width"]), height=int(monitor["height"])
            )
        except CaptureError:
            self.stop()
            raise
        except Exception as exc:
            self.stop()
            raise CaptureError(f"cannot initialize mss: {exc}") from exc
        super().start()

    def stop(self) -> None:
        if self._sct is not None:
            with suppress(Exception):
                self._sct.close()
        self._sct = None
        self._monitor = None
        super().stop()

    def _require_monitor(self) -> dict[str, Any]:
        self._ensure_started()
        if self._monitor is None:  # pragma: no cover - start() guarantees this
            raise CaptureError("mss monitor is not initialized")
        return self._monitor

    @property
    def output(self) -> str | None:
        """Name of the monitor being captured, when the platform reports one."""
        monitor = self._monitor
        if not monitor:
            return None
        names = _monitor_names(monitor)
        return names[0] if names else None

    def select_output(self, name: str | None) -> bool:
        """Retarget capture to monitor ``name`` (``None`` = primary monitor).

        Returns ``True`` when the captured monitor changed, so callers can
        rebind the OCR box to the new resolution.
        """
        if self._sct is None:
            return False
        monitors = self._sct.monitors
        monitor = select_monitor(monitors, name)
        if monitor is None:
            return False
        if _same_monitor(monitor, self._monitor):
            if name:
                self.requested_output = name
            return False
        self._monitor = monitor
        self.requested_output = name or self.requested_output
        self._screen_size = Size(
            width=int(monitor["width"]), height=int(monitor["height"])
        )
        return True

    def screen_size(self) -> Size:
        monitor = self._require_monitor()
        return Size(width=int(monitor["width"]), height=int(monitor["height"]))

    def grab(self, region: Region | None = None) -> CaptureFrame:
        monitor = self._require_monitor()
        if region is None:
            target = monitor
        else:
            self.validate_region(region)
            target = {
                "left": int(monitor["left"]) + region.x,
                "top": int(monitor["top"]) + region.y,
                "width": region.width,
                "height": region.height,
            }
        try:
            raw = np.asarray(self._sct.grab(target))  # type: ignore[union-attr]
        except Exception as exc:
            hint = " (Wayland is unsupported; use grim)" if sys.platform.startswith("linux") else ""
            raise CaptureError(f"mss grab failed{hint}: {exc}") from exc
        if raw.size == 0:
            raise CaptureError("mss returned an empty frame")
        if raw.ndim == 3 and raw.shape[2] == 4:
            image = cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR)
        elif raw.ndim == 3 and raw.shape[2] == 3:
            image = raw
        else:
            raise CaptureError(f"unexpected mss frame shape: {raw.shape}")
        frame = CaptureFrame(image=image, timestamp=timestamp(), region=region)
        if region is None:
            self._screen_size = frame.size
        return frame

    @classmethod
    def platform_note(cls) -> str:
        if sys.platform.startswith("linux"):
            return "X11 (Wayland not supported)"
        if sys.platform.startswith("win"):
            return "Windows fallback"
        return "portable fallback"
