"""Debounce noisy OCR reads into a stable, locked world position.

The coordinate model is tiny and confuses digits that look alike, so a single
frame can read ``-153`` as ``-453``, ``153`` or ``-438`` with high confidence.
The gate therefore trusts *agreement over time* instead of any single read:

* the first lock needs two consecutive reads that agree;
* a far read (not a clean sign mirror) is only accepted when the recent reads
  form a smooth path: a least-squares line with a small residual. Standing
  still and sprinting both fit such a line; random digit slips do not;
* while standing still the smoothed position is used, so one bad frame cannot
  shift the dot;
* a sign flip is held until it repeats many times;
* a real teleport relocks after a hold, and missing reads keep the last
  position for a grace period so menus and flashes do not make it flicker.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from tracker.coordinates import WorldCoordinate

LOCKED = "LOCKED"
PAUSED = "PAUSED"
SEARCHING = "SEARCHING"

# Reads used to fit the motion line.
MOTION_WINDOW = 5
# A coherent path has a small residual around its line (world units).
MOTION_RESIDUAL = 45.0
# Fast travel aside, the player cannot move faster than this per frame
# (~1500 units = 15 m at 2 fps).
MOTION_MAX_STEP = 2000.0
# How close a new read must be to the line's prediction to count as the path.
MOTION_PREDICT = 250.0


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
    # Reads closer than this to the lock are ordinary movement and accepted.
    jump_tolerance: float = 25.0
    # A far, non-mirror read needs a coherent motion line before it moves the dot.
    motion_window: int = MOTION_WINDOW
    motion_residual: float = MOTION_RESIDUAL
    motion_max_step: float = MOTION_MAX_STEP

    coord: WorldCoordinate | None = None
    last_accept: float = 0.0
    _pending: WorldCoordinate | None = field(default=None, repr=False)
    _pending_count: int = 0
    _mirror_coord: WorldCoordinate | None = field(default=None, repr=False)
    _mirror_streak: int = 0
    _recent: list[WorldCoordinate] = field(default_factory=list, repr=False)

    def reset(self) -> None:
        self.coord = None
        self.last_accept = 0.0
        self._pending = None
        self._pending_count = 0
        self._mirror_coord = None
        self._mirror_streak = 0
        self._recent.clear()

    def _motion(self) -> tuple[float, WorldCoordinate] | None:
        """Fit a line to the recent reads.

        Returns ``(speed, predicted_next)`` when the reads form a coherent path
        (small residual, plausible speed), otherwise ``None``.
        """
        window = self._recent[-self.motion_window :]
        if len(window) < 3:
            return None
        steps = len(window) - 1
        xs = [read.x for read in window]
        ys = [read.y for read in window]
        ts = list(range(len(window)))

        def fit(values: list[float]) -> tuple[float, float, float]:
            n = len(ts)
            mean_t = sum(ts) / n
            mean_v = sum(values) / n
            denom = sum((t - mean_t) ** 2 for t in ts)
            slope = sum((t - mean_t) * (v - mean_v) for t, v in zip(ts, values, strict=False)) / denom
            intercept = mean_v - slope * mean_t
            residual = math.sqrt(
                sum((v - (slope * t + intercept)) ** 2 for t, v in zip(ts, values, strict=False)) / n
            )
            return slope, intercept, residual

        sx, ix, rx = fit(xs)
        sy, iy, ry = fit(ys)
        if max(rx, ry) > self.motion_residual:
            return None
        speed = math.hypot(sx, sy)
        if speed * steps > self.motion_max_step * steps:
            return None
        predicted = WorldCoordinate(x=sx * (ts[-1] + 1) + ix, y=sy * (ts[-1] + 1) + iy, z=window[-1].z)
        return speed, predicted

    def offer(self, coord: WorldCoordinate | None, now: float) -> str:
        """Feed one candidate and return ``LOCKED``/``PAUSED``/``SEARCHING``."""
        if coord is None:
            if self.coord is not None and now - self.last_accept <= self.hold_seconds:
                return PAUSED
            self.reset()
            return SEARCHING

        self._recent.append(coord)
        if len(self._recent) > max(8, self.motion_window):
            self._recent.pop(0)

        if self.coord is None:
            # First lock: two agreeing reads, or a coherent motion line when
            # the player is already moving (sprints never repeat a coordinate).
            if (
                self._pending is not None
                and math.dist(_xy(coord), _xy(self._pending)) <= self.tolerance
            ):
                self._pending_count += 1
            elif self._pending is not None:
                motion = self._motion()
                if motion is not None and math.dist(
                    _xy(coord), _xy(motion[1])
                ) <= MOTION_PREDICT:
                    self._pending_count += 1
                else:
                    self._pending = coord
                    self._pending_count = 1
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
        if mirror_confirmed or distance <= self.jump_tolerance:
            # Normal walking moves a few units per frame; this is always safe.
            self.coord = coord
            self.last_accept = now
            return LOCKED

        motion = self._motion()
        if motion is not None:
            speed, predicted = motion
            if (
                distance <= self.max_jump
                and math.dist(_xy(coord), _xy(predicted)) <= MOTION_PREDICT
            ):
                # The read fits a smooth path: use the line's value to filter jitter.
                self.coord = predicted if speed < 80 else coord
                self.last_accept = now
                return LOCKED

        if distance > self.max_jump and now - self.last_accept > self.hold_seconds:
            # A real teleport / fast travel: drop the old lock and re-confirm.
            self.reset()
            return self.offer(coord, now)
        return PAUSED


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
