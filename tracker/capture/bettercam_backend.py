"""Windows DXGI capture via ``bettercam`` with color/format normalization.

``bettercam`` is an optional dependency and cannot be exercised on Linux CI.
The implementation is defensive: it requests BGR output when supported and
otherwise normalizes whatever channel layout the camera returns.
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


class BetterCamBackend(CaptureBackend):
    name = "bettercam"
    supports_region = True

    def __init__(self, device_idx: int = 0, output_idx: int = 0) -> None:
        super().__init__()
        self.device_idx = device_idx
        self.output_idx = output_idx
        self._camera: Any | None = None

    @classmethod
    def is_available(cls) -> bool:
        if not sys.platform.startswith("win"):
            return False
        return importlib.util.find_spec("bettercam") is not None

    def start(self) -> None:
        if self._started:
            return
        if not self.is_available():
            raise CaptureError(
                "bettercam backend requires Windows and 'pip install bettercam'"
            )
        try:
            import bettercam

            try:
                camera = bettercam.create(
                    device_idx=self.device_idx,
                    output_idx=self.output_idx,
                    output_color="BGR",
                )
            except TypeError:
                # Older releases do not expose output_color.
                camera = bettercam.create(
                    device_idx=self.device_idx,
                    output_idx=self.output_idx,
                )
        except Exception as exc:
            raise CaptureError(f"cannot initialize bettercam: {exc}") from exc
        if camera is None:
            raise CaptureError("bettercam could not create a camera for this device")
        self._camera = camera
        super().start()

    def stop(self) -> None:
        camera = self._camera
        self._camera = None
        if camera is not None:
            with suppress(Exception):
                camera.release()
        super().stop()

    def _normalize(self, raw: np.ndarray | None) -> np.ndarray:
        if raw is None or raw.size == 0:
            raise CaptureError("bettercam returned an empty frame")
        if raw.ndim == 3 and raw.shape[2] == 4:
            return cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR)
        if raw.ndim == 3 and raw.shape[2] == 3:
            return raw
        raise CaptureError(f"unexpected bettercam frame shape: {raw.shape}")

    def screen_size(self) -> Size:
        self._ensure_started()
        if self._screen_size is None:
            self._screen_size = self.grab(None).size
        return self._screen_size

    def grab(self, region: Region | None = None) -> CaptureFrame:
        self._ensure_started()
        if self._camera is None:  # pragma: no cover - start() guarantees this
            raise CaptureError("bettercam camera is not initialized")
        if region is not None:
            self.validate_region(region)
            try:
                raw = self._camera.grab(region=region.to_bettercam_box())
            except Exception as exc:
                raise CaptureError(f"bettercam region grab failed: {exc}") from exc
        else:
            try:
                raw = self._camera.grab()
            except Exception as exc:
                raise CaptureError(f"bettercam grab failed: {exc}") from exc
        image = self._normalize(raw)
        frame = CaptureFrame(image=image, timestamp=timestamp(), region=region)
        if region is None:
            self._screen_size = frame.size
        return frame
