from __future__ import annotations

import numpy as np
import pytest

from tracker.config import TrackingConfig
from tracker.cv.matcher import MatchResult
from tracker.cv.tracker import PositionTracker, TrackState


def result(
    x: float,
    y: float,
    confidence: float,
    stage: str = "global",
) -> MatchResult:
    return MatchResult(
        x=x,
        y=y,
        confidence=confidence,
        scale=1.64,
        stage=stage,
        template_width=328,
        template_height=328,
    )


class FakeMatcher:
    def __init__(
        self,
        global_results: list[MatchResult],
        local_results: list[MatchResult] | None = None,
    ) -> None:
        self.global_results = list(global_results)
        self.local_results = list(local_results or [])
        self.calls: list[str] = []

    def global_search(self, minimap_image: np.ndarray) -> MatchResult:
        self.calls.append("global")
        return self.global_results.pop(0)

    def local_track(
        self,
        minimap_image: np.ndarray,
        last_center: tuple[float, float],
        radius: int | float,
    ) -> MatchResult:
        self.calls.append(f"local:{radius}")
        return self.local_results.pop(0)


def config(**overrides) -> TrackingConfig:
    values = {
        "confidence_threshold": 0.53,
        "lost_lock_after": 2,
        "max_jump_px": 300,
        "ema_alpha": 0.5,
        "local_search_radius": 50,
    }
    values.update(overrides)
    return TrackingConfig(**values)


def test_initial_search_then_lock() -> None:
    matcher = FakeMatcher([result(0, 0, 0.2), result(1000, 700, 0.7)])
    tracker = PositionTracker(matcher, config(), clock=lambda: 123.0)
    frame = np.zeros((10, 10, 3), dtype=np.uint8)

    first = tracker.update(frame)
    assert first.state == TrackState.SEARCHING
    assert first.x is None and first.y is None
    assert first.to_payload()["x"] is None
    assert first.timestamp == 123.0

    second = tracker.update(frame)
    assert second.state == TrackState.LOCKED
    assert (second.x, second.y) == (1000, 700)
    assert second.confidence == 0.7
    assert second.to_payload() == {
        "x": 1000.0,
        "y": 700.0,
        "confidence": 0.7,
        "state": "LOCKED",
        "timestamp": 123.0,
    }
    assert matcher.calls == ["global", "global"]


def test_low_confidence_pauses_then_lost_lock_then_relocks() -> None:
    matcher = FakeMatcher(
        global_results=[result(1000, 700, 0.7), result(1400, 900, 0.66)],
        local_results=[
            result(1010, 705, 0.65, stage="local"),
            result(1015, 708, 0.3, stage="local"),
            result(1018, 710, 0.3, stage="local"),
        ],
    )
    tracker = PositionTracker(matcher, config())
    frame = np.zeros((10, 10, 3), dtype=np.uint8)

    assert tracker.update(frame).state == TrackState.LOCKED
    locked = tracker.update(frame)
    # EMA alpha 0.5: (1000,700) -> (1010,705) becomes (1005,702.5)
    assert (locked.x, locked.y) == (1005, 702.5)

    paused = tracker.update(frame)
    assert paused.state == TrackState.PAUSED
    assert (paused.x, paused.y) == (1005, 702.5)
    assert paused.stage == "hold"

    lost = tracker.update(frame)
    assert lost.state == TrackState.LOST_LOCK
    assert (lost.x, lost.y) == (1005, 702.5)

    relocked = tracker.update(frame)
    assert relocked.state == TrackState.LOCKED
    assert (relocked.x, relocked.y) == (1400, 900)  # teleport accepted by global
    assert matcher.calls == ["global", "local:50", "local:50", "local:50", "global"]


def test_jump_gate_rejects_suspicious_local_match() -> None:
    matcher = FakeMatcher(
        global_results=[result(100, 100, 0.7), result(950, 120, 0.7)],
        local_results=[result(900, 100, 0.9, stage="local")],
    )
    tracker = PositionTracker(matcher, config())
    frame = np.zeros((10, 10, 3), dtype=np.uint8)

    tracker.update(frame)
    rejected = tracker.update(frame)
    assert rejected.state == TrackState.LOST_LOCK
    assert (rejected.x, rejected.y) == (100, 100)

    relocked = tracker.update(frame)
    assert relocked.state == TrackState.LOCKED
    assert (relocked.x, relocked.y) == (950, 120)


def test_reset_and_ema_zero() -> None:
    matcher = FakeMatcher(
        global_results=[result(100, 100, 0.7), result(200, 200, 0.7)],
        local_results=[result(110, 110, 0.7, stage="local")],
    )
    tracker = PositionTracker(matcher, config(ema_alpha=0))
    frame = np.zeros((10, 10, 3), dtype=np.uint8)
    tracker.update(frame)
    unchanged = tracker.update(frame)
    assert (unchanged.x, unchanged.y) == (110, 110)  # alpha=0 means no smoothing

    tracker.reset()
    assert tracker.state == TrackState.SEARCHING
    assert tracker.position is None
    assert tracker.last_update is None

    relocked = tracker.update(frame)
    assert relocked.state == TrackState.LOCKED
    assert (relocked.x, relocked.y) == (200, 200)

    tracker.reset()
    with pytest.raises(IndexError):
        tracker.update(frame)  # fake matcher has no global results left
