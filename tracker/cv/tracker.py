"""Position tracker state machine with stability filters.

States follow the PRD: ``SEARCHING`` (no lock yet), ``LOCKED``, ``PAUSED``
(hold last valid position while confidence is low) and ``LOST_LOCK`` (about to
re-run a global search). ``DISCONNECTED`` is a transport concern handled by
the websocket layer / frontend.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import numpy as np

from ..config import TrackingConfig
from .matcher import MapMatcher, MatchingError, MatchResult


class TrackState(StrEnum):
    LOCKED = "LOCKED"
    SEARCHING = "SEARCHING"
    PAUSED = "PAUSED"
    LOST_LOCK = "LOST_LOCK"
    DISCONNECTED = "DISCONNECTED"


class MatcherProtocol(Protocol):
    def global_search(self, minimap_image: np.ndarray) -> MatchResult: ...

    def local_track(
        self,
        minimap_image: np.ndarray,
        last_center: tuple[float, float],
        radius: int | float,
    ) -> MatchResult: ...


@dataclass(frozen=True)
class PositionUpdate:
    """One tracker tick. Coordinates are world-map pixels (``None`` before lock)."""

    x: float | None
    y: float | None
    confidence: float
    state: TrackState
    timestamp: float
    stage: str | None = None

    @property
    def has_position(self) -> bool:
        return self.x is not None and self.y is not None

    def to_payload(self) -> dict[str, float | str | None]:
        return {
            "x": round(self.x, 2) if self.x is not None else None,
            "y": round(self.y, 2) if self.y is not None else None,
            "confidence": round(float(self.confidence), 4),
            "state": self.state.value,
            "timestamp": round(float(self.timestamp), 3),
        }


class PositionTracker:
    """Turn successive minimap crops into filtered map coordinates."""

    def __init__(
        self,
        matcher: MapMatcher | MatcherProtocol,
        config: TrackingConfig | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.matcher = matcher
        self.config = config or TrackingConfig()
        self.clock = clock
        self._state = TrackState.SEARCHING
        self._position: tuple[float, float] | None = None
        self._low_confidence_count = 0
        self._last_update: PositionUpdate | None = None

    @property
    def state(self) -> TrackState:
        return self._state

    @property
    def position(self) -> tuple[float, float] | None:
        return self._position

    @property
    def last_update(self) -> PositionUpdate | None:
        return self._last_update

    def reset(self) -> None:
        self._state = TrackState.SEARCHING
        self._position = None
        self._low_confidence_count = 0
        self._last_update = None

    def _held_update(
        self, confidence: float, timestamp: float, state: TrackState
    ) -> PositionUpdate:
        assert self._position is not None
        update = PositionUpdate(
            x=self._position[0],
            y=self._position[1],
            confidence=confidence,
            state=state,
            timestamp=timestamp,
            stage="hold",
        )
        self._last_update = update
        return update

    def _apply_ema(self, result: MatchResult) -> tuple[float, float]:
        alpha = self.config.ema_alpha
        if self._position is None or alpha <= 0 or alpha >= 1:
            return result.x, result.y
        previous_x, previous_y = self._position
        return (
            alpha * result.x + (1 - alpha) * previous_x,
            alpha * result.y + (1 - alpha) * previous_y,
        )

    def update(
        self, minimap_image: np.ndarray, timestamp: float | None = None
    ) -> PositionUpdate:
        """Process one minimap crop and return the filtered position."""
        tick_time = self.clock() if timestamp is None else float(timestamp)
        use_global = self._position is None or self._state in (
            TrackState.SEARCHING,
            TrackState.LOST_LOCK,
        )

        if use_global:
            result = self.matcher.global_search(minimap_image)
        else:
            result = self.matcher.local_track(
                minimap_image,
                self._position,
                self.config.local_search_radius,
            )

        confidence = float(result.confidence)
        if confidence < self.config.confidence_threshold:
            self._low_confidence_count += 1
            if self._position is None:
                self._state = TrackState.SEARCHING
                update = PositionUpdate(
                    x=None,
                    y=None,
                    confidence=confidence,
                    state=self._state,
                    timestamp=tick_time,
                    stage=result.stage,
                )
                self._last_update = update
                return update
            if self._low_confidence_count >= self.config.lost_lock_after:
                self._state = TrackState.LOST_LOCK
            else:
                self._state = TrackState.PAUSED
            return self._held_update(confidence, tick_time, self._state)

        if not use_global and self._position is not None:
            jump = math.hypot(
                result.x - self._position[0], result.y - self._position[1]
            )
            if jump > self.config.max_jump_px:
                # Reject the suspicious jump and force a global re-lock next tick.
                self._state = TrackState.LOST_LOCK
                self._low_confidence_count = 0
                return self._held_update(confidence, tick_time, self._state)

        self._position = (
            (result.x, result.y) if use_global else self._apply_ema(result)
        )
        self._state = TrackState.LOCKED
        self._low_confidence_count = 0
        update = PositionUpdate(
            x=self._position[0],
            y=self._position[1],
            confidence=confidence,
            state=self._state,
            timestamp=tick_time,
            stage=result.stage,
        )
        self._last_update = update
        return update


__all__ = [
    "MatcherProtocol",
    "MatchingError",
    "PositionTracker",
    "PositionUpdate",
    "TrackState",
]
