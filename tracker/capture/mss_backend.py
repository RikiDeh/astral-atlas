"""Cross-platform capture via ``mss`` (X11, Windows, macOS).

On Wayland, ``mss`` usually captures a black screen through XWayland, which
is why the registry prefers ``grim`` there. Use ``mss`` on X11 and as the
portable Windows fallback.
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


class MssBackend(CaptureBackend):
    name = "mss"
    supports_region = True

    def __init__(self) -> None:
        super().__init__()
        self._sct: Any | None = None
        self._monitor: dict[str, int] | None = None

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
            self._sct = mss.mss()
            monitors = self._sct.monitors
            if len(monitors) < 2:
                raise CaptureError("mss did not report a primary monitor")
            self._monitor = monitors[1]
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

    def _require_monitor(self) -> dict[str, int]:
        self._ensure_started()
        if self._monitor is None:  # pragma: no cover - start() guarantees this
            raise CaptureError("mss monitor is not initialized")
        return self._monitor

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
            raise CaptureError(
                f"mss grab failed (Wayland is unsupported; use grim): {exc}"
            ) from exc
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
