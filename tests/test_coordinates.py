"""Tests for mapping in-game coordinates onto stitched region maps."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from tracker.coordinates import (
    RegionMeta,
    WorldCoordinate,
    game_to_pixel,
    load_all_regions,
    load_overworld_regions,
    parse_coordinate_text,
    resolve_fix,
    resolve_matches,
    resolve_overworld_fix,
    resolve_text,
)

MENGZHOU = RegionMeta(
    region="mengzhou",
    frame=8,
    min_x=-12,
    max_x=-3,
    min_y=-2,
    max_y=4,
    width=10 * 1024,
    height=7 * 1024,
)

# 华胥院药店 marker exported from Kuro's raw point data. The reference
# screenshot (-6996,-733) was taken at Huaxu Academy with the HUD showing
# "49m" to the objective, which pins the projection end-to-end.
HUAXU_PHARMACY = (4837.21, 3168.89)


def test_parse_comma_form() -> None:
    coord = parse_coordinate_text("-7194,-879,-224 2026-12-15 09:52:52+7 HD")
    assert coord == WorldCoordinate(x=-7194.0, y=-879.0, z=-224.0)


def test_parse_without_commas() -> None:
    # OCR frequently drops the commas.
    coord = parse_coordinate_text("-7194-879-224 2026-12-1 09:52")
    assert coord == WorldCoordinate(x=-7194.0, y=-879.0, z=-224.0)


def test_parse_missing_triple_returns_none() -> None:
    assert parse_coordinate_text("2026-12-15 HD") is None


def test_parse_rejects_non_finite() -> None:
    assert parse_coordinate_text("abc,-879,-224") is None


def test_resolve_mengzhou() -> None:
    fix = resolve_overworld_fix(
        WorldCoordinate(x=-7194.0, y=-879.0, z=-224.0), [MENGZHOU]
    )
    assert fix is not None
    assert fix.region == "mengzhou"
    assert 4640 < fix.x < 4650
    assert 3030 < fix.y < 3045


def test_screenshot_huaxu_anchor() -> None:
    """The real screenshot's readout must land next to the Huaxu Academy shop."""
    fix = resolve_overworld_fix(
        WorldCoordinate(x=-6996.0, y=-733.0, z=-231.0), [MENGZHOU]
    )
    assert fix is not None
    assert fix.region == "mengzhou"
    assert 4878 < fix.x < 4886
    assert 3208 < fix.y < 3217
    # The in-game HUD in the same frame says the objective is 49 m away.
    distance_px = math.dist((fix.x, fix.y), HUAXU_PHARMACY)
    assert distance_px < 100  # ~52 game units at 1.205 px/unit


def test_roysurface_hud_example_maps_to_ui_pixels() -> None:
    # HUD -1060,-5495,501 on Frostlands Surface (tile X -4..2, tile Y 4..13)
    # landed at pixel (3843.0, 6692.1) in the UI.
    px, py = game_to_pixel(-1060.0, -5495.0, min_tile_x=-4, max_tile_y=13)
    assert round(px, 1) == 3843.0
    assert round(py, 1) == 6692.1


def test_game_to_pixel_matches_kuro_tile_grid() -> None:
    # 850 world units = 1024 px; tile X = floor(x/850 + 1); tile Y is north-up.
    assert game_to_pixel(0.0, 0.0, min_tile_x=0, max_tile_y=0) == (1024.0, 0.0)
    assert game_to_pixel(850.0, 850.0, min_tile_x=0, max_tile_y=0) == (2048.0, 1024.0)
    # readout_y increases southward, so a negative y is north (top of the crop).
    assert game_to_pixel(0.0, -850.0, min_tile_x=0, max_tile_y=1) == (1024.0, 0.0)


def test_projection_is_not_vertically_mirrored() -> None:
    north = resolve_overworld_fix(WorldCoordinate(-7194.0, -1600.0, 0.0), [MENGZHOU])
    south = resolve_overworld_fix(WorldCoordinate(-7194.0, 700.0, 0.0), [MENGZHOU])
    assert north is not None and south is not None
    # readout_y increases southward, so a larger y is lower on the image.
    assert south.y > north.y


def test_resolve_outside_all_regions() -> None:
    fix = resolve_overworld_fix(
        WorldCoordinate(x=900000.0, y=900000.0, z=0.0), [MENGZHOU]
    )
    assert fix is None


def test_resolve_text_roundtrip() -> None:
    fix = resolve_text("-7194,-879,-224", _maps_dir_with(MENGZHOU))
    assert fix is not None
    assert fix.region == "mengzhou"


def _maps_dir_with(*metas: RegionMeta) -> Path:
    import tempfile

    directory = Path(tempfile.mkdtemp())
    for meta in metas:
        (directory / f"{meta.region}_meta.json").write_text(
            json.dumps(
                {
                    "region": meta.region,
                    "frame": meta.frame,
                    "minX": meta.min_x,
                    "maxX": meta.max_x,
                    "minY": meta.min_y,
                    "maxY": meta.max_y,
                    "width": meta.width,
                    "height": meta.height,
                }
            ),
            encoding="utf-8",
        )
    return directory


def test_load_overworld_regions_filters_frame() -> None:
    sub = RegionMeta(
        region="lahai",
        frame=906,
        min_x=0,
        max_x=1,
        min_y=0,
        max_y=1,
        width=2048,
        height=2048,
    )
    regions = load_overworld_regions(_maps_dir_with(MENGZHOU, sub))
    assert [r.region for r in regions] == ["mengzhou"]


@pytest.mark.parametrize("text", ["", "no numbers here", "1,2"])
def test_parse_degenerate(text: str) -> None:
    assert parse_coordinate_text(text) is None


def test_resolve_fix_submap() -> None:
    tethys = RegionMeta(
        region="tethys",
        frame=900,
        min_x=0,
        max_x=5,
        min_y=0,
        max_y=5,
        width=6144,
        height=6144,
    )
    # (-800,-4200) is inside Tethys' tile bounds but outside the overworld.
    coord = WorldCoordinate(x=-800.0, y=-4200.0, z=0.0)
    fix = resolve_fix(coord, [tethys], frame=900)
    assert fix is not None
    assert fix.region == "tethys"
    assert abs(fix.x - game_to_pixel(-800.0, -4200.0, 0, 5)[0]) < 1e-6
    assert abs(fix.y - game_to_pixel(-800.0, -4200.0, 0, 5)[1]) < 1e-6


def test_resolve_fix_prefers_overworld() -> None:
    # Local sub-map coordinates can overlap the overworld range, so the
    # overworld wins unless the caller pins a frame.
    over = RegionMeta(
        region="jinzhou",
        frame=8,
        min_x=-4,
        max_x=6,
        min_y=-8,
        max_y=4,
        width=11 * 1024,
        height=13 * 1024,
    )
    sub = RegionMeta(
        region="tethys",
        frame=900,
        min_x=0,
        max_x=5,
        min_y=0,
        max_y=5,
        width=6144,
        height=6144,
    )
    coord = WorldCoordinate(x=0.0, y=0.0, z=0.0)
    fix = resolve_fix(coord, [sub, over])
    assert fix is not None and fix.region == "jinzhou"

    pinned = resolve_fix(coord, [sub, over], frame=900)
    assert pinned is not None and pinned.region == "tethys"


def test_resolve_matches_returns_overlapping_submap_and_overworld() -> None:
    """Lahai coordinates also fall inside Frostlands Surface; keep both."""
    roysurface = RegionMeta(
        region="roysurface",
        frame=8,
        min_x=-4,
        max_x=2,
        min_y=4,
        max_y=13,
        width=7 * 1024,
        height=10 * 1024,
    )
    lahai = RegionMeta(
        region="lahai",
        frame=906,
        min_x=-7,
        max_x=4,
        min_y=3,
        max_y=13,
        width=12 * 1024,
        height=11 * 1024,
    )
    coord = WorldCoordinate(x=148.6, y=-6345.3, z=0.0)
    matches = resolve_matches(coord, [roysurface, lahai])
    assert [match.region for match in matches] == ["roysurface", "lahai"]
    assert [match.frame for match in matches] == [8, 906]

    lahai_match = matches[1]
    expected_x, expected_y = game_to_pixel(148.6, -6345.3, -7, 13)
    assert math.isclose(lahai_match.x, expected_x, abs_tol=1e-6)
    assert math.isclose(lahai_match.y, expected_y, abs_tol=1e-6)

    # Primary resolution stays overworld-first unless the scene is pinned.
    primary = resolve_fix(coord, [roysurface, lahai])
    assert primary is not None and primary.region == "roysurface"
    pinned = resolve_fix(coord, [roysurface, lahai], frame=906)
    assert pinned is not None and pinned.region == "lahai"
    pinned_matches = resolve_matches(coord, [roysurface, lahai], frame=906)
    assert [match.region for match in pinned_matches] == ["lahai"]


def test_real_submap_areas_resolve_to_their_own_map() -> None:
    """Every imported sub-map (Lahai included) must match its own bounds."""
    maps_dir = Path(__file__).resolve().parents[1] / "assets" / "maps"
    regions_json = maps_dir.parent / "kuro_cache" / "regions.json"
    if not maps_dir.is_dir() or not regions_json.is_file():
        pytest.skip("local Kuro assets are not imported")
    regions = load_all_regions(maps_dir)
    if not any(meta.region == "lahai" for meta in regions):
        pytest.skip("Lahai manifest is not imported")
    data = json.loads(regions_json.read_text(encoding="utf-8"))
    checked = 0
    for region in data.get("regions", []):
        if region.get("kind") != "subworld":
            continue
        for area in region.get("areas", []):
            coord = WorldCoordinate(x=float(area["gameX"]), y=float(area["gameY"]), z=0.0)
            matches = resolve_matches(coord, regions)
            assert any(match.region == region["id"] for match in matches), (
                f"{region['id']} area {area.get('name')} is missing from its own map "
                f"(matches: {[match.region for match in matches]})"
            )
            checked += 1
    assert checked > 0
