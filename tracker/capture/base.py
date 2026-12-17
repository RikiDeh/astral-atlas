"""Common capture backend interface.

Every backend returns BGR uint8 frames so downstream OpenCV code is
platform-independent. Region coordinates are relative to the captured
screen/monitor (the same space used by calibration).
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

import numpy as np

from ..geometry import Region, Size, ensure_inside
from ..imageio import write_image


class CaptureError(RuntimeError):
    """Raised when a backend cannot start or a frame cannot be captured."""


@dataclass
class CaptureFrame:
    """A single BGR frame plus metadata."""

    image: np.ndarray
    timestamp: float
    region: Region | None = None
    # Monotonic source frame counter when the backend exposes one (portal).
    # It keeps advancing while the source is alive even when the pixels are
    # identical, so a frozen value means the captured surface stopped.
    sequence: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.image, np.ndarray):
            raise CaptureError(f"frame image must be a numpy array, got {type(self.image)!r}")
        if self.image.ndim != 3 or self.image.shape[2] != 3:
            raise CaptureError(
                f"frame must be HxWx3 BGR, got shape {self.image.shape}"
            )
        if self.image.dtype != np.uint8:
            raise CaptureError(f"frame must be uint8, got {self.image.dtype}")

    @property
    def width(self) -> int:
        return int(self.image.shape[1])

    @property
    def height(self) -> int:
        return int(self.image.shape[0])

    @property
    def size(self) -> Size:
        return Size(self.width, self.height)

    def save(self, path: str | Path) -> Path:
        return write_image(path, self.image)


class CaptureBackend(ABC):
    """Base class for passive screen capture backends."""

    name: ClassVar[str] = "base"
    supports_region: ClassVar[bool] = True

    def __init__(self) -> None:
        self._started = False
        self._screen_size: Size | None = None

    def start(self) -> None:
        """Acquire any resources needed for grabbing (idempotent)."""
        self._started = True

    def stop(self) -> None:
        """Release resources (idempotent)."""
        self._started = False

    def __enter__(self) -> CaptureBackend:
        self.start()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.stop()

    def _ensure_started(self) -> None:
        if not self._started:
            self.start()

    @classmethod
    def is_available(cls) -> bool:
        """Whether this backend can run on the current machine."""
        return False

    @abstractmethod
    def grab(self, region: Region | None = None) -> CaptureFrame:
        """Capture a full frame (region=None) or a region of the screen."""

    @abstractmethod
    def screen_size(self) -> Size:
        """Size of the capture surface in pixels."""

    def validate_region(self, region: Region | None) -> Region | None:
        if region is None:
            return None
        if not self.supports_region:
            raise CaptureError(f"backend {self.name!r} does not support region capture")
        ensure_inside(region, self.screen_size())
        return region

    def grab_safely(self, region: Region | None = None) -> CaptureFrame:
        try:
            return self.grab(region)
        except CaptureError:
            raise
        except Exception as exc:  # pragma: no cover - backend specific failure
            raise CaptureError(f"{self.name} capture failed: {exc}") from exc


def timestamp() -> float:
    return time.time()
