from __future__ import annotations

import pytest

from tracker.geometry import (
    GeometryError,
    Region,
    RegionRatio,
    Size,
    ensure_inside,
    parse_region,
)


def test_size_validates_positive_integers() -> None:
    size = Size(1920, 1080)
    assert size.area == 1920 * 1080
    assert size.to_dict() == {"width": 1920, "height": 1080}
    assert Size.from_dict({"width": "640", "height": "480"}) == Size(640, 480)

    with pytest.raises(GeometryError):
        Size(0, 10)
    with pytest.raises(GeometryError):
        Size(10, -1)
    with pytest.raises(GeometryError):
        Size(10.0, 10)  # type: ignore[arg-type]


def test_region_properties_and_backend_boxes() -> None:
    region = Region(x=10, y=20, width=30, height=40)
    assert region.right == 40
    assert region.bottom == 60
    assert region.center == (25, 40)
    assert region.size == Size(30, 40)
    assert region.to_grim_geometry() == "10,20 30x40"
    assert region.to_mss_monitor() == {"left": 10, "top": 20, "width": 30, "height": 40}
    # BetterCam boxes are inclusive.
    assert region.to_bettercam_box() == (10, 20, 39, 59)
    assert Region.from_dict(region.to_dict()) == region


def test_region_validation_and_containment() -> None:
    with pytest.raises(GeometryError):
        Region(-1, 0, 10, 10)
    with pytest.raises(GeometryError):
        Region(0, 0, 0, 10)

    outer = Region(0, 0, 100, 100)
    assert outer.contains(Region(10, 10, 20, 20))
    assert not outer.contains(Region(90, 90, 20, 20))


def test_ensure_inside() -> None:
    screen = Size(1920, 1080)
    region = Region(1500, 40, 260, 260)
    assert ensure_inside(region, screen) == region
    with pytest.raises(GeometryError):
        ensure_inside(Region(1800, 900, 260, 260), screen)


def test_parse_region_accepts_common_formats() -> None:
    expected = Region(1590, 40, 260, 260)
    assert parse_region("1590,40,260,260") == expected
    assert parse_region("1590,40 260x260") == expected
    assert parse_region(" 1590 , 40 , 260 , 260 ") == expected
    with pytest.raises(GeometryError):
        parse_region("1590,40,260")
    with pytest.raises(GeometryError):
        parse_region("a,b,c,d")


def test_region_ratio_round_trips() -> None:
    screen = Size(1920, 1080)
    region = Region(1500, 60, 260, 240)
    ratio = RegionRatio.from_region(region, screen)
    assert ratio.to_region(screen) == region
    assert RegionRatio.from_dict(ratio.to_dict()) == ratio

    with pytest.raises(GeometryError):
        RegionRatio.from_region(Region(1800, 0, 200, 100), screen)
    with pytest.raises(GeometryError):
        RegionRatio(x=0.9, y=0.0, width=0.2, height=0.1)
    with pytest.raises(GeometryError):
        RegionRatio(x=-0.1, y=0.0, width=0.1, height=0.1)
