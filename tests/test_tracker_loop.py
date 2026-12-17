"""Tests for the tracker loop's staleness and transition guards."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tracker.capture.base import CaptureFrame

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def tracker_script():
    path = ROOT / "scripts" / "run_coord_tracker.py"
    spec = importlib.util.spec_from_file_location("run_coord_tracker", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_transition_hold_is_capped(tracker_script) -> None:
    read = SimpleNamespace(coord=object())
    assert tracker_script.hold_transition_read(True, read, 0.5)
    assert not tracker_script.hold_transition_read(
        True, read, tracker_script.HUD_HOLD_SECONDS + 0.1
    )
    # A stable HUD is read normally; a missing read or non-transition never holds.
    assert not tracker_script.hold_transition_read(False, read, 0.1)
    assert not tracker_script.hold_transition_read(True, SimpleNamespace(coord=None), 0.1)
    assert not tracker_script.hold_transition_read(True, None, 0.1)


def test_capture_is_stale_after_timeout(tracker_script) -> None:
    assert not tracker_script.capture_is_stale(100.0, 99.0)
    stale_at = 100.0 - tracker_script.CAPTURE_STALE_SECONDS - 0.1
    assert tracker_script.capture_is_stale(100.0, stale_at)


def test_capture_frame_carries_source_sequence() -> None:
    image = np.zeros((2, 2, 3), dtype=np.uint8)
    assert CaptureFrame(image=image, timestamp=0.0, sequence=7).sequence == 7
    assert CaptureFrame(image=image, timestamp=0.0).sequence is None
