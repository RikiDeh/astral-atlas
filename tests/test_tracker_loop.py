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


def test_crop_unchanged_skips_ocr(tracker_script) -> None:
    frame = np.full((24, 240, 3), 40, dtype=np.uint8)
    assert not tracker_script.crop_unchanged(None, frame)
    assert tracker_script.crop_unchanged(frame.copy(), frame)
    # A single changed pixel (new coordinate digit) must trigger a fresh read.
    moved = frame.copy()
    moved[4, 4, 0] = 41
    assert not tracker_script.crop_unchanged(frame, moved)
    # Different shapes never match (resolution / band change).
    assert not tracker_script.crop_unchanged(frame, frame[:12])


def test_band_region_scales_with_resolution(tracker_script) -> None:
    band = tracker_script.band_region_for((1920, 1080))
    assert (band.x, band.y, band.width, band.height) == (0, 1030, 440, 50)
    qhd = tracker_script.band_region_for((2560, 1440))
    assert qhd.y == 1373
    assert qhd.width > band.width
    # Ultrawide: the band widens to reach a pillarboxed readout.
    ultrawide = tracker_script.band_region_for((3440, 1440))
    assert ultrawide.width == int(440 * 3440 / 1920) + 760
    assert ultrawide.right <= 3440
    # The band stays inside the frame at every common aspect ratio.
    for size in (
        (1920, 1080),
        (2560, 1440),
        (1920, 1200),
        (1280, 720),
        (3440, 1440),
        (5120, 1440),
        (2560, 1080),
    ):
        region = tracker_script.band_region_for(size)
        assert region.x == 0
        assert region.y + region.height <= size[1]
        assert region.x + region.width <= size[0]


def test_auto_backend_uses_platform_default(tracker_script, monkeypatch) -> None:
    """auto must not prefer the portal: an open screencast burns compositor CPU."""
    assert tracker_script.resolve_backend_name("mss") == "mss"
    assert tracker_script.resolve_backend_name("grim") == "grim"
    assert tracker_script.resolve_backend_name("portal") == "portal"
    monkeypatch.setattr("tracker.capture.detect_backend_name", lambda: "grim")
    assert tracker_script.resolve_backend_name("auto") == "grim"
    monkeypatch.setattr("tracker.capture.detect_backend_name", lambda: "mss")
    assert tracker_script.resolve_backend_name("auto") == "mss"


def test_cli_accepts_output_and_game_class(tracker_script) -> None:
    args = tracker_script.build_parser().parse_args(
        ["--output", "HDMI-A-1", "--game-class", "mygame,other"]
    )
    assert args.output == "HDMI-A-1"
    assert args.game_class == "mygame,other"


def test_create_capture_backend_forwards_output_only_to_grim(
    tracker_script, monkeypatch
) -> None:
    captured = {}

    def fake_create(name, **options):
        captured["name"] = name
        captured["options"] = options
        return object()

    monkeypatch.setattr("tracker.capture.create_backend", fake_create)
    tracker_script.create_capture_backend("grim", "HDMI-A-1")
    assert captured == {"name": "grim", "options": {"output": "HDMI-A-1"}}
    tracker_script.create_capture_backend("mss", "HDMI-A-1")
    assert captured == {"name": "mss", "options": {"output": "HDMI-A-1"}}
    tracker_script.create_capture_backend("bettercam", "HDMI-A-1")
    assert captured == {"name": "bettercam", "options": {}}
