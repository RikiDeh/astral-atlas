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


def test_sign_flip_is_held_until_confirmed() -> None:
    gate = FixGate(confirm_frames=1)
    assert gate.offer(_c(-6830, -834), 0.0) == LOCKED
    flipped = _c(-6830, 834)
    # A dropped Y minus is a mirror: one frame must not move the dot.
    for step in range(1, 6):
        assert gate.offer(flipped, step * 0.5) == PAUSED
    assert gate.offer(flipped, 3.0) == LOCKED
    assert gate.coord == flipped


def test_intermittent_sign_flip_never_moves_the_dot() -> None:
    gate = FixGate(confirm_frames=1)
    assert gate.offer(_c(-6830, -834), 0.0) == LOCKED
    for step in range(10):
        assert gate.offer(_c(-6830, 834), 1.0 + step * 2) == PAUSED
        assert gate.offer(_c(-6830, -834), 2.0 + step * 2) == LOCKED
    assert gate.coord == _c(-6830, -834)


def test_x_sign_flip_is_also_held() -> None:
    gate = FixGate(confirm_frames=1)
    assert gate.offer(_c(-6996, -733), 0.0) == LOCKED
    assert gate.offer(_c(6996, -733), 0.5) == PAUSED
    assert gate.coord == _c(-6996, -733)


def test_single_far_spike_never_moves_the_dot() -> None:
    """A dropped digit (-153 -> -453) must not drag the dot, even repeated."""
    from tracker.coordinates import WorldCoordinate as C

    gate = FixGate()
    gate.offer(C(-153.0, -138.0, 0.0), 0.0)
    assert gate.offer(C(-153.0, -138.0, 0.0), 0.5) == LOCKED
    assert gate.offer(C(-453.0, -138.0, 0.0), 1.0) == PAUSED
    assert gate.coord.x == -153.0
    assert gate.offer(C(-153.0, -138.0, 0.0), 1.5) == LOCKED


def test_sustained_movement_still_locks() -> None:
    from tracker.coordinates import WorldCoordinate as C

    gate = FixGate()
    gate.offer(C(0.0, 0.0, 0.0), 0.0)
    gate.offer(C(0.0, 0.0, 0.0), 0.5)
    states = [gate.offer(C(200.0 * (i + 1), 0.0, 0.0), 1.0 + i * 0.5) for i in range(5)]
    assert LOCKED in states
    assert gate.coord.x == 1000.0


def test_teleport_relocks_after_the_hold_window() -> None:
    from tracker.coordinates import WorldCoordinate as C

    gate = FixGate()
    gate.offer(C(0.0, 0.0, 0.0), 0.0)
    gate.offer(C(0.0, 0.0, 0.0), 0.5)
    for i in range(5):
        gate.offer(C(5000.0, 5000.0, 0.0), 1.0 + i * 2.0)
    assert gate.coord is not None
    assert gate.coord.x == 5000.0


def test_noise_burst_does_not_move_a_stationary_dot() -> None:
    """Most reads are correct but digit slips come in bursts; the line fit wins."""
    truth = _c(-153, -138)
    slips = [_c(-453, -138), _c(453, -138), _c(153, -138), _c(-153, -438)]
    gate = FixGate()
    stream = [truth, truth, truth, slips[0], slips[1], truth, truth, slips[2], slips[3], truth] * 4
    seen: list[tuple[float, float]] = []
    for index, read in enumerate(stream):
        gate.offer(read, index * 0.5)
        if gate.coord is not None:
            seen.append((gate.coord.x, gate.coord.y))
    assert seen
    assert set(seen) == {(-153, -138)}


def test_running_path_is_followed() -> None:
    gate = FixGate()
    for index in range(12):
        gate.offer(_c(150 * index, -30 * index), index * 0.5)
    assert gate.coord is not None
    assert gate.coord.x > 1000


def test_dropped_leading_digit_never_moves_the_dot() -> None:
    """Live 1440p bug: ``1373`` read as ``375`` must not teleport the dot."""
    gate = FixGate()
    assert gate.offer(_c(1373, 724), 0.0) == SEARCHING
    assert gate.offer(_c(1373, 724), 0.5) == LOCKED
    # The OCR loses the leading '1' for a few frames.
    for step in range(5):
        assert gate.offer(_c(375, 726), 1.0 + step * 0.5) == PAUSED
    assert gate.coord == _c(1373, 724)
    # The next clean read locks normally again.
    assert gate.offer(_c(1373, 724), 4.0) == LOCKED


def test_dropped_digit_on_either_axis_is_held() -> None:
    gate = FixGate()
    assert gate.offer(_c(1388, 732), 0.0) == SEARCHING
    assert gate.offer(_c(1388, 732), 0.5) == LOCKED
    assert gate.offer(_c(388, 732), 1.0) == PAUSED
    assert gate.offer(_c(1388, 32), 1.5) == PAUSED
    assert gate.coord == _c(1388, 732)


def test_real_teleport_to_a_shorter_coordinate_still_relocks() -> None:
    """A genuine fast travel (both axes move) must not be mistaken for digit loss."""
    gate = FixGate()
    gate.offer(_c(1373, 724), 0.0)
    gate.offer(_c(1373, 724), 0.5)
    # Both axes move, so this is a real jump; after the hold window the old
    # lock is dropped and the new position confirms.
    states = [gate.offer(_c(375, -6000), 1.0 + i * 0.5) for i in range(15)]
    assert LOCKED in states
    assert gate.coord == _c(375, -6000)


def test_hold_keeps_the_position_without_a_time_limit() -> None:
    """Hiding the game must not expire the last fix like a failed read does."""
    gate = FixGate(hold_seconds=2.0)
    assert gate.offer(_c(1373, 724), 0.0) == SEARCHING
    assert gate.offer(_c(1373, 724), 0.5) == LOCKED
    # A failed read would expire after hold_seconds...
    assert gate.offer(None, 1.0) == PAUSED
    assert gate.offer(None, 10.0) == SEARCHING
    # ...but holding (game hidden) keeps the dot indefinitely.
    gate = FixGate(hold_seconds=2.0)
    gate.offer(_c(1373, 724), 0.0)
    gate.offer(_c(1373, 724), 0.5)
    for step in range(20):
        assert gate.hold(1.0 + step * 5.0) == PAUSED
    assert gate.coord == _c(1373, 724)


def test_hold_without_a_lock_is_searching() -> None:
    gate = FixGate()
    assert gate.hold(0.0) == SEARCHING
