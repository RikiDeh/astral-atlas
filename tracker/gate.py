"""Debounce noisy OCR reads into a stable, locked world position.

OCR occasionally misreads a digit or a sign. Requiring the same read on two
consecutive frames before the first lock removes almost all of those spikes,
and a jump filter keeps a locked dot from teleporting to a garbage read. The
previous fix is held for a short grace period so brief occlusions (menus, a
bright flash) don't make the dot flicker.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from tracker.coordinates import WorldCoordinate

LOCKED = "LOCKED"
PAUSED = "PAUSED"
SEARCHING = "SEARCHING"


@dataclass
class FixGate:
    """Turn a stream of candidate coordinates into a stable locked position."""

    confirm_frames: int = 2
    max_jump: float = 1500.0
    hold_seconds: float = 6.0
    tolerance: float = 5.0

    coord: WorldCoordinate | None = None
    last_accept: float = 0.0
    _pending: WorldCoordinate | None = field(default=None, repr=False)
    _pending_count: int = 0

    def reset(self) -> None:
        self.coord = None
        self.last_accept = 0.0
        self._pending = None
        self._pending_count = 0

    def offer(self, coord: WorldCoordinate | None, now: float) -> str:
        """Feed one candidate and return ``LOCKED``/``PAUSED``/``SEARCHING``."""
        if coord is None:
            if self.coord is not None and now - self.last_accept <= self.hold_seconds:
                return PAUSED
            self.reset()
            return SEARCHING

        if self.coord is None:
            if (
                self._pending is not None
                and math.dist(_xy(coord), _xy(self._pending)) <= self.tolerance
            ):
                self._pending_count += 1
            else:
                self._pending = coord
                self._pending_count = 1
            if self._pending_count >= max(1, self.confirm_frames):
                self.coord = coord
                self.last_accept = now
                self._pending = None
                self._pending_count = 0
                return LOCKED
            return SEARCHING

        if math.dist(_xy(coord), _xy(self.coord)) <= self.max_jump:
            self.coord = coord
            self.last_accept = now
            return LOCKED

        if now - self.last_accept > self.hold_seconds:
            # A real teleport / fast travel: drop the old lock and re-confirm.
            self.reset()
            return self.offer(coord, now)
        return PAUSED


def _xy(coord: WorldCoordinate) -> tuple[float, float]:
    return coord.x, coord.y
