from __future__ import annotations

import numpy as np
import pytest

from tracker.calibration import (
    CalibrationToolError,
    compute_scale_from_points,
    fit_for_display,
)


def test_compute_scale_from_horizontal_landmarks() -> None:
    result = compute_scale_from_points(
        minimap_a=(0, 0),
        minimap_b=(10, 0),
        map_a=(100, 200),
        map_b=(140, 200),
    )
    assert result.scale == pytest.approx(4.0)
    assert result.offset == pytest.approx((100.0, 200.0))
    assert result.map_point((5, 0)) == pytest.approx((120.0, 200.0))
    data = result.to_dict()
    assert data["scale"] == pytest.approx(4.0)


def test_compute_scale_from_diagonal_landmarks() -> None:
    result = compute_scale_from_points(
        minimap_a=(10, 10),
        minimap_b=(13, 14),
        map_a=(1000, 2000),
        map_b=(1036, 2048),
    )
    assert result.scale == pytest.approx(12.0)
    assert result.map_point((10, 10)) == pytest.approx((1000.0, 2000.0))
    assert result.map_point((13, 14)) == pytest.approx((1036.0, 2048.0))


def test_compute_scale_rejects_degenerate_landmarks() -> None:
    with pytest.raises(CalibrationToolError, match="minimap landmarks"):
        compute_scale_from_points((1, 1), (1, 1), (0, 0), (10, 10))
    with pytest.raises(CalibrationToolError, match="world-map landmarks"):
        compute_scale_from_points((0, 0), (10, 0), (5, 5), (5, 5))
    with pytest.raises(CalibrationToolError, match="pair"):
        compute_scale_from_points((0, 0, 0), (1, 1), (0, 0), (10, 10))


def test_fit_for_display_downscales_large_images() -> None:
    image = np.zeros((2000, 3000, 3), dtype=np.uint8)
    display, factor = fit_for_display(image, max_width=1500, max_height=800)
    assert factor == pytest.approx(0.4)
    assert display.shape[:2] == (800, 1200)

    small = np.zeros((100, 200, 3), dtype=np.uint8)
    display, factor = fit_for_display(small)
    assert factor == 1.0
    assert display is small

    with pytest.raises(CalibrationToolError):
        fit_for_display(np.zeros((0, 0, 3), dtype=np.uint8))
