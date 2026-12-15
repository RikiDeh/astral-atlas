"""Tests for the screenshot<->world coordinate bridge transform."""

from __future__ import annotations

import pytest

from tracker.bridge import (
    BridgeError,
    BridgeTransform,
    fit_bridge,
    load_bridge,
    save_bridge,
)

PAIRS = [
    ((0.0, 0.0), (100.0, -50.0)),
    ((100.0, 0.0), (300.0, -50.0)),
    ((0.0, 100.0), (100.0, 150.0)),
    ((100.0, 100.0), (300.0, 150.0)),
    ((50.0, 30.0), (200.0, 10.0)),
    ((200.0, 150.0), (500.0, 250.0)),
    ((300.0, 20.0), (700.0, -10.0)),
    ((40.0, 220.0), (180.0, 390.0)),
]


def test_fit_maps_world() -> None:
    # world = 2 * screen + (100, -50)
    bridge = fit_bridge(PAIRS)
    wx, wy = bridge.apply(37.0, 91.0)
    assert abs(wx - (2 * 37 + 100)) < 5
    assert abs(wy - (2 * 91 - 50)) < 5
    assert bridge.samples >= 6


def test_fit_requires_four_pairs() -> None:
    with pytest.raises(BridgeError):
        fit_bridge(PAIRS[:3])


def test_save_load_roundtrip(tmp_path) -> None:
    bridge = fit_bridge(PAIRS)
    path = tmp_path / "bridge.json"
    save_bridge(bridge, path)
    loaded = load_bridge(path)
    assert loaded.apply(12.0, 34.0) == pytest.approx(bridge.apply(12.0, 34.0))


def test_from_dict_rejects_bad_matrix() -> None:
    with pytest.raises(BridgeError):
        BridgeTransform.from_dict({"matrix": [[1, 2]]})
