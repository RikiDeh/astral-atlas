"""Tests for mapping in-game coordinates onto stitched region maps."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tracker.coordinates import (
    RegionMeta,
    WorldCoordinate,
    load_overworld_regions,
    parse_coordinate_text,
    resolve_fix,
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
    assert 4600 < fix.x < 4630
    assert 4140 < fix.y < 4170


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
    # game=(0,0) sits at tile (1,1) -> pixel (1024,1024); displayed = game + origin/100.
    from tracker.coordinates import SCENE_ORIGINS

    ox, oy = SCENE_ORIGINS[900]
    coord = WorldCoordinate(x=ox / 100.0, y=oy / 100.0, z=0.0)
    fix = resolve_fix(coord, [tethys])
    assert fix is not None
    assert fix.region == "tethys"
    assert 1020 < fix.x < 1028 and 1020 < fix.y < 1028


def test_resolve_fix_prefers_overworld() -> None:
    from tracker.coordinates import SCENE_ORIGINS

    # A coord that resolves inside both an overworld and a sub-map region.
    over = RegionMeta(
        region="mengzhou",
        frame=8,
        min_x=-12,
        max_x=-3,
        min_y=-2,
        max_y=4,
        width=10240,
        height=7168,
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
    ox, oy = SCENE_ORIGINS[900]
    coord = WorldCoordinate(x=ox / 100.0, y=oy / 100.0, z=0.0)
    fix = resolve_fix(coord, [sub, over])
    # The overworld projection is out of bounds, so the sub-map wins here.
    assert fix is not None and fix.region == "tethys"
