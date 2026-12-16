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
    # A dropped leading minus turns x -> -x (or y -> -y) while the other axis
    # stays put. Upstream blocks that mirror until it repeats, so one bad read
    # can never drag the dot across the origin.
    mirror_tolerance: float = 45.0
    mirror_confirm_frames: int = 6

    coord: WorldCoordinate | None = None
    last_accept: float = 0.0
    # A read that is far from the lock but not a clean mirror (a dropped
    # digit turns -153 into -453, or -438) must repeat before it moves the dot.
    jump_tolerance: float = 25.0
    jump_confirm_frames: int = 3
    # Consecutive far reads closer than this to each other form one move
    # (sprinting / flying); an OCR spike returns to the lock next frame.
    jump_chain: float = 300.0
    _pending: WorldCoordinate | None = field(default=None, repr=False)
    _pending_count: int = 0
    _mirror_coord: WorldCoordinate | None = field(default=None, repr=False)
    _mirror_streak: int = 0
    _jump_coord: WorldCoordinate | None = field(default=None, repr=False)
    _jump_streak: int = 0

    def reset(self) -> None:
        self.coord = None
        self.last_accept = 0.0
        self._pending = None
        self._pending_count = 0
        self._mirror_coord = None
        self._mirror_streak = 0
        self._jump_coord = None
        self._jump_streak = 0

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

        mirror_confirmed = False
        if _is_mirror(coord, self.coord, self.mirror_tolerance):
            if (
                self._mirror_coord is not None
                and math.dist(_xy(coord), _xy(self._mirror_coord)) <= 25.0
            ):
                self._mirror_streak += 1
            else:
                self._mirror_coord = coord
                self._mirror_streak = 1
            if self._mirror_streak < self.mirror_confirm_frames:
                self.last_accept = now
                return PAUSED
            mirror_confirmed = True
        self._mirror_streak = 0
        self._mirror_coord = None

        distance = math.dist(_xy(coord), _xy(self.coord))
        if not mirror_confirmed and distance > self.max_jump:
            if now - self.last_accept > self.hold_seconds:
                # A real teleport / fast travel: drop the old lock and re-confirm.
                self.reset()
                return self.offer(coord, now)
            return PAUSED

        if not mirror_confirmed and distance > self.jump_tolerance:
            # Could be a fast sprint or a corrupted digit; only move once the
            # far reads keep coming and stay mutually consistent. One OCR slip
            # never drags the dot, while continuous movement still locks.
            if (
                self._jump_coord is not None
                and math.dist(_xy(coord), _xy(self._jump_coord)) <= self.jump_chain
            ):
                self._jump_streak += 1
            else:
                self._jump_streak = 1
            self._jump_coord = coord
            needed = self.jump_confirm_frames
            if now - self.last_accept > self.hold_seconds:
                # The dot has not moved for a while, so this is a teleport or a
                # long sprint: two consistent reads are enough.
                needed = 2
            if self._jump_streak < needed:
                self.last_accept = now
                return PAUSED
            # Confirmed movement: keep the chain alive for the next frame so a
            # continuous sprint does not stall again after every accepted fix.
            self.coord = coord
            self.last_accept = now
            return LOCKED
        self._jump_coord = None
        self._jump_streak = 0

        self.coord = coord
        self.last_accept = now
        return LOCKED


def _is_mirror(
    coord: WorldCoordinate, reference: WorldCoordinate, tolerance: float
) -> bool:
    """True when one axis is sign-flipped and the other is unchanged."""
    mirror_x = (
        abs(coord.x + reference.x) <= tolerance
        and abs(coord.y - reference.y) <= tolerance
        and abs(reference.x) > tolerance
    )
    mirror_y = (
        abs(coord.x - reference.x) <= tolerance
        and abs(coord.y + reference.y) <= tolerance
        and abs(reference.y) > tolerance
    )
    return mirror_x or mirror_y


def _xy(coord: WorldCoordinate) -> tuple[float, float]:
    return coord.x, coord.y
