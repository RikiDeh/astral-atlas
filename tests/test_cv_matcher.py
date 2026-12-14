from __future__ import annotations

import cv2
import numpy as np
import pytest

from tracker.cv.matcher import MapMatcher, MatchingError
from tracker.geometry import Size


def synthetic_map(width: int = 1400, height: int = 1000, seed: int = 7) -> np.ndarray:
    """Deterministic textured map with unique local structure."""
    rng = np.random.default_rng(seed)
    noise = rng.integers(0, 256, (height, width), dtype=np.uint8)
    texture = cv2.GaussianBlur(noise, (9, 9), 0)
    image = cv2.cvtColor(texture, cv2.COLOR_GRAY2BGR)
    cv2.circle(image, (760, 520), 150, (190, 120, 40), -1)
    cv2.circle(image, (760, 520), 90, (40, 160, 200), -1)
    cv2.rectangle(image, (950, 300), (1200, 520), (90, 200, 90), -1)
    cv2.line(image, (100, 900), (1300, 120), (255, 255, 255), 7)
    return image


def test_prepare_template_scales_and_masks() -> None:
    world = synthetic_map()
    minimap = world[420:620, 660:860].copy()
    matcher = MapMatcher(world, scale_ratio=1.5, mask_inner_radius=30, mask_outer_radius=80)
    prepared = matcher.prepare_template(minimap)
    assert prepared.native_size == Size(200, 200)
    assert (prepared.width, prepared.height) == (300, 300)
    assert prepared.mask.shape == (300, 300)
    assert prepared.mask[150, 150] == 0

    assert matcher.map_size == Size(1400, 1000)
    with pytest.raises(MatchingError, match="larger than map"):
        MapMatcher(world, scale_ratio=20).prepare_template(minimap)


def test_global_search_finds_known_centre() -> None:
    world = synthetic_map()
    center = (420.0, 260.0)
    x0, y0 = int(center[0]) - 100, int(center[1]) - 100
    minimap = world[y0 : y0 + 200, x0 : x0 + 200].copy()
    minimap = cv2.GaussianBlur(minimap, (3, 3), 0)

    matcher = MapMatcher(world, scale_ratio=1.0, mask_inner_radius=30, mask_outer_radius=80)
    result = matcher.global_search(minimap)
    assert result.stage == "global"
    assert result.x == pytest.approx(center[0], abs=2)
    assert result.y == pytest.approx(center[1], abs=2)
    assert result.confidence > 0.7
    assert (result.template_width, result.template_height) == (200, 200)


def test_local_track_recovers_from_nearby_guess() -> None:
    world = synthetic_map()
    center = (300.0, 800.0)
    minimap = world[700:900, 200:400].copy()
    matcher = MapMatcher(world, scale_ratio=1.0, mask_inner_radius=28, mask_outer_radius=82)
    result = matcher.local_track(minimap, last_center=(250.0, 760.0), radius=120)
    assert result.stage == "local"
    assert result.x == pytest.approx(center[0], abs=2)
    assert result.y == pytest.approx(center[1], abs=2)


def test_scale_ratio_maps_minimap_to_world() -> None:
    world = synthetic_map()
    native = world[160:360, 320:520].copy()
    minimap = cv2.resize(native, (100, 100), interpolation=cv2.INTER_AREA)
    matcher = MapMatcher(world, scale_ratio=2.0, mask_inner_radius=15, mask_outer_radius=40)
    result = matcher.global_search(minimap)
    assert result.scale == 2.0
    assert result.x == pytest.approx(420.0, abs=5)
    assert result.y == pytest.approx(260.0, abs=5)


def test_matcher_validation() -> None:
    world = synthetic_map(320, 240)
    with pytest.raises(MatchingError):
        MapMatcher(np.zeros((0, 0, 3), dtype=np.uint8), 1.0)
    with pytest.raises(MatchingError):
        MapMatcher(world, scale_ratio=0)
    with pytest.raises(MatchingError):
        MapMatcher(world, scale_ratio=1.0, coarse_factor=0)
    with pytest.raises(MatchingError):
        MapMatcher(world, scale_ratio=1.0).prepare_template(np.zeros((0, 0, 3), dtype=np.uint8))


def test_local_track_outside_map_is_rejected() -> None:
    matcher = MapMatcher(synthetic_map(320, 240), 1.0)
    minimap = np.zeros((60, 60, 3), dtype=np.uint8)
    with pytest.raises(MatchingError):
        matcher.local_track(minimap, last_center=(-500, -500), radius=0)
