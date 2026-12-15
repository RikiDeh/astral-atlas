"""Tests for the OCR debounce / lock gate."""

from __future__ import annotations

from tracker.coordinates import WorldCoordinate
from tracker.gate import LOCKED, PAUSED, SEARCHING, FixGate


def _c(x: float, y: float) -> WorldCoordinate:
    return WorldCoordinate(x=x, y=y, z=0.0)


def test_requires_two_agreeing_frames() -> None:
    gate = FixGate(confirm_frames=2)
    assert gate.offer(_c(-6996, -733), 0.0) == SEARCHING
    assert gate.offer(_c(-6996, -733), 0.5) == LOCKED
    assert gate.coord == _c(-6996, -733)


def test_disagreeing_frames_do_not_lock() -> None:
    gate = FixGate(confirm_frames=2)
    assert gate.offer(_c(-6996, -733), 0.0) == SEARCHING
    assert gate.offer(_c(6996, -733), 0.5) == SEARCHING
    assert gate.offer(_c(-6996, -733), 1.0) == SEARCHING
    assert gate.offer(_c(-6996, -733), 1.5) == LOCKED


def test_jump_is_held_then_relocks() -> None:
    gate = FixGate(confirm_frames=1, max_jump=100.0, hold_seconds=2.0)
    assert gate.offer(_c(0, 0), 0.0) == LOCKED
    assert gate.offer(_c(5000, 5000), 1.0) == PAUSED
    # After the grace period the old lock is dropped and the new spot confirms.
    assert gate.offer(_c(5000, 5000), 3.5) in (SEARCHING, LOCKED)
    assert gate.offer(_c(5000, 5000), 4.0) == LOCKED
    assert gate.coord == _c(5000, 5000)


def test_missing_read_holds_then_searches() -> None:
    gate = FixGate(confirm_frames=1, hold_seconds=2.0)
    assert gate.offer(_c(10, 20), 0.0) == LOCKED
    assert gate.offer(None, 1.0) == PAUSED
    assert gate.offer(None, 3.0) == SEARCHING
    assert gate.coord is None


def test_small_movement_updates() -> None:
    gate = FixGate(confirm_frames=1, max_jump=100.0)
    assert gate.offer(_c(0, 0), 0.0) == LOCKED
    assert gate.offer(_c(10, 10), 0.5) == LOCKED
    assert gate.coord == _c(10, 10)
