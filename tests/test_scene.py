"""Tests for layered-scene detection from the HUD minimap."""

from __future__ import annotations

import cv2
import numpy as np

from tracker.coordinates import RegionMeta
from tracker.scene import (
    LayeredSceneDetector,
    SceneLock,
    SceneScore,
    minimap_box,
    minimap_crop,
    palette_signature,
    signature_distance,
)

TILE = 1024


def _solid_tile(color: tuple[int, int, int]) -> np.ndarray:
    """A 1024x1024 RGBA tile filled with one BGR colour."""
    tile = np.zeros((TILE, TILE, 4), dtype=np.uint8)
    tile[:, :, 0] = color[0]
    tile[:, :, 1] = color[1]
    tile[:, :, 2] = color[2]
    tile[:, :, 3] = 255
    return tile


def _meta(region: str, frame: int) -> RegionMeta:
    return RegionMeta(
        region=region,
        frame=frame,
        min_x=0,
        max_x=1,
        min_y=-1,
        max_y=0,
        width=2 * TILE,
        height=2 * TILE,
    )


def _write_map(tiles_dir, frame: int, color: tuple[int, int, int]) -> None:
    folder = tiles_dir / str(frame)
    folder.mkdir(parents=True, exist_ok=True)
    for tx in (0, 1):
        for ty in (-1, 0):
            cv2.imwrite(
                str(folder / f"{frame}_{tx}_{ty}.png"),
                _solid_tile(color),
            )


def test_minimap_box_scales_with_frame() -> None:
    assert minimap_box((1920, 1080)) == (24, 22, 158)
    doubled = minimap_box((3840, 2160))
    assert doubled is not None
    assert doubled == (48, 44, 316)
    assert minimap_box((120, 80)) is None
    assert minimap_box((0, 0)) is None


def test_minimap_crop_is_square_and_inside_frame() -> None:
    frame = np.zeros((1080, 2560, 3), dtype=np.uint8)
    crop = minimap_crop(frame)
    assert crop is not None
    assert crop.shape[0] == crop.shape[1]
    assert crop.shape[0] >= 24


def test_palette_signature_separates_green_from_snow() -> None:
    size = 64
    mask = np.ones((size, size), dtype=bool)
    green = np.full((size, size, 3), (48, 140, 60), dtype=np.uint8)
    snow = np.full((size, size, 3), (235, 240, 245), dtype=np.uint8)
    ocean = np.full((size, size, 3), (52, 38, 4), dtype=np.uint8)

    green_sig = palette_signature(green, mask)
    snow_sig = palette_signature(snow, mask)
    ocean_sig = palette_signature(ocean, mask)
    assert green_sig is not None and snow_sig is not None and ocean_sig is not None

    assert signature_distance(green_sig, green_sig) < 1e-6
    assert signature_distance(green_sig, snow_sig) > 0.5
    # Snow is mostly neutral, so it lands in the extra neutral bin.
    assert snow_sig[-1] > 0.9
    assert green_sig[-1] < 0.1
    assert signature_distance(green_sig, ocean_sig) > 0.2


def test_palette_signature_rejects_empty_patch() -> None:
    mask = np.ones((8, 8), dtype=bool)
    assert palette_signature(np.zeros((0, 0, 3), dtype=np.uint8), mask) is None
    assert palette_signature(np.zeros((8, 8, 3), dtype=np.uint8), mask) is None


def test_scene_lock_needs_confirm_frames() -> None:
    lock = SceneLock(confirm=3, release=2, margin=0.05)
    scores = [SceneScore("lahai", 0.10), SceneScore("roysurface", 0.40)]

    first = lock.update(scores)
    assert first.region is None
    assert not first.stable

    lock.update(scores)
    assert lock.region is None

    third = lock.update(scores)
    assert third.region == "lahai"
    assert third.stable
    assert third.margin > 0.05


def test_scene_lock_ignores_ambiguous_frames() -> None:
    lock = SceneLock(confirm=2, release=2, margin=0.10)
    close = [SceneScore("lahai", 0.20), SceneScore("roysurface", 0.24)]
    for _ in range(5):
        decision = lock.update(close)
        assert decision.region is None


def test_scene_lock_keeps_scene_through_a_single_flip() -> None:
    lock = SceneLock(confirm=1, release=3, margin=0.05)
    lah = [SceneScore("lahai", 0.10), SceneScore("roysurface", 0.40)]
    frost = [SceneScore("roysurface", 0.10), SceneScore("lahai", 0.40)]

    assert lock.update(lah).region == "lahai"
    lock.update(frost)
    lock.update(frost)
    assert lock.region == "lahai"
    decision = lock.update(frost)
    assert decision.region == "roysurface"


def test_scene_lock_adopts_the_only_candidate() -> None:
    lock = SceneLock(confirm=2, release=2, margin=0.05)
    lock.update([SceneScore("lahai", 0.10), SceneScore("roysurface", 0.40)])
    lock.update([SceneScore("lahai", 0.10), SceneScore("roysurface", 0.40)])
    assert lock.region == "lahai"

    assert lock.update([SceneScore("roysurface", 0.30)]).region == "roysurface"

    decision = lock.update([])
    assert decision.region == "roysurface"


def test_detector_ranks_the_matching_tiles_first(tmp_path) -> None:
    tiles = tmp_path / "tiles"
    _write_map(tiles, 906, (60, 140, 48))  # lush scene
    _write_map(tiles, 8, (240, 242, 245))  # snow scene

    detector = LayeredSceneDetector(tiles, scale=2)
    assert detector.available

    lush = _meta("lahai", 906)
    snow = _meta("roysurface", 8)
    sample = detector.sampler.sample(lush, 500, 500, 180)
    assert sample is not None
    patch, valid = sample
    minimap = cv2.resize(patch, (158, 158), interpolation=cv2.INTER_AREA)

    scores = detector.score(minimap, [(lush, 500.0, 500.0), (snow, 500.0, 500.0)])
    assert [score.region for score in scores] == ["lahai", "roysurface"]
    assert scores[1].distance - scores[0].distance > 0.05


def test_detector_skips_candidates_without_tiles(tmp_path) -> None:
    tiles = tmp_path / "tiles"
    _write_map(tiles, 906, (60, 140, 48))
    detector = LayeredSceneDetector(tiles, scale=2)
    lush = _meta("lahai", 906)
    missing = _meta("roysurface", 8)
    sample = detector.sampler.sample(lush, 500, 500, 180)
    assert sample is not None
    patch, _ = sample
    minimap = cv2.resize(patch, (158, 158), interpolation=cv2.INTER_AREA)

    scores = detector.score(minimap, [(missing, 500.0, 500.0)])
    assert scores == []

    assert not LayeredSceneDetector(tmp_path / "absent").available
