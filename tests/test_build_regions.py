"""Tests for the per-scene calibration folded into chart affines."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _builder():
    path = ROOT / "scripts" / "build_web_regions.py"
    spec = importlib.util.spec_from_file_location("build_web_regions", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_apply_calibration_keeps_affine_without_scene_data() -> None:
    builder = _builder()
    affine = {"A": [[2.0, 0.0], [0.0, 2.0]], "t": [10.0, 20.0]}
    assert builder._apply_calibration(affine, 8, None) is affine
    assert builder._apply_calibration(affine, 8, {"scenes": {}}) is affine


def test_apply_calibration_folds_scale_about_sample_centroid() -> None:
    builder = _builder()
    calibration = {
        "scenes": {
            "Demo": {
                "state": 909,
                "coordinateTransform": {"scale": 1.2052, "originX": 0.0, "originY": 0.0},
                "samples": [
                    {"game": {"x": 0.0, "y": 0.0}, "map": {"x": 0.0, "y": 0.0}},
                    {"game": {"x": 2000.0, "y": 0.0}, "map": {"x": 0.0, "y": 0.0}},
                ],
            }
        }
    }
    affine = {"A": [[2.0, 0.0], [0.0, 2.0]], "t": [0.0, 0.0]}
    corrected = builder._apply_calibration(affine, 909, calibration)
    ratio = 1.2052 / builder.LEGACY_PX_PER_HUD
    assert abs(ratio - 1.0) < 0.01
    # The centroid (1000, 0) must map to the same chart pixel as before.
    old = affine["A"][0][0] * 1000.0 + affine["t"][0]
    new = (
        corrected["A"][0][0] * 1000.0
        + corrected["A"][0][1] * 0.0
        + corrected["t"][0]
    )
    assert abs(new - old) < 1e-6
    # A point 1000 units away scales by the measured ratio.
    far = corrected["A"][0][0] * 2000.0 + corrected["t"][0]
    assert abs(far - (2.0 * 1000.0 + 2.0 * ratio * 1000.0)) < 1e-6
