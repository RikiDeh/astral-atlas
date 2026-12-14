from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from tracker.config import AppConfig
from tracker.cv.matcher import MapMatcher
from tracker.cv.tracker import PositionTracker, TrackState
from tracker.geometry import Region
from tracker.imageio import read_image

ROOT = Path(__file__).resolve().parents[1]
SCREEN = ROOT / "assets" / "sample_screen.png"
WORLD_MAP = ROOT / "assets" / "sample_map_zoom_in.png"
CONFIG = ROOT / "config.json"

pytestmark = pytest.mark.skipif(
    not (SCREEN.is_file() and WORLD_MAP.is_file()),
    reason="Phase 0 assets from the game are not present (assets/ is local-only)",
)


def phase0_inputs() -> tuple[Region, float, AppConfig | None, np.ndarray, np.ndarray]:
    screen = read_image(SCREEN)
    world_map = read_image(WORLD_MAP)
    config = AppConfig.load(CONFIG) if CONFIG.is_file() else None
    if config is not None and config.calibration is not None:
        roi = config.calibration.roi_px
        scale = config.calibration.scale_ratio or 1.64
    else:
        roi = Region(32, 23, 200, 200)
        scale = 1.64
    crop = screen[roi.y : roi.bottom, roi.x : roi.right]
    return roi, scale, config, crop, world_map


def test_phase0_global_search_locks_on_character() -> None:
    _, scale, config, crop, world_map = phase0_inputs()
    matcher = MapMatcher(
        world_map,
        scale_ratio=scale,
        mask_inner_radius=config.tracking.mask_inner_radius if config else 26,
        mask_outer_radius=config.tracking.mask_outer_radius if config else 86,
    )
    result = matcher.global_search(crop)
    assert result.stage == "global"
    assert result.x == pytest.approx(1024, abs=3)
    assert result.y == pytest.approx(750, abs=3)
    assert result.confidence >= 0.60
    assert result.scale == pytest.approx(scale)


def test_phase0_local_tracking_and_state_machine() -> None:
    _, scale, config, crop, world_map = phase0_inputs()
    matcher = MapMatcher(
        world_map,
        scale_ratio=scale,
        mask_inner_radius=config.tracking.mask_inner_radius if config else 26,
        mask_outer_radius=config.tracking.mask_outer_radius if config else 86,
    )
    tracker = PositionTracker(matcher, config.tracking if config else None)
    first = tracker.update(crop)
    assert first.state == TrackState.LOCKED
    assert first.x == pytest.approx(1024, abs=3)
    assert first.y == pytest.approx(750, abs=3)

    local = tracker.update(crop)
    assert local.state == TrackState.LOCKED
    assert local.stage == "local"
    payload = local.to_payload()
    assert payload["state"] == "LOCKED"
    assert payload["confidence"] >= 0.60
