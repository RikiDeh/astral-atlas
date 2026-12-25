"""Tests for the offline tracker simulation used to exercise the overlay."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from tracker.coordinates import RegionMeta

ROOT = Path(__file__).resolve().parents[1]


def _sim():
    path = ROOT / "scripts" / "simulate_tracker.py"
    spec = importlib.util.spec_from_file_location("simulate_tracker", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _region(name: str, frame: int, x0: float, y0: float) -> RegionMeta:
    # Identity affine with an offset: chart pixel = world + offset.
    return RegionMeta(
        region=name,
        frame=frame,
        min_x=0,
        max_x=0,
        min_y=0,
        max_y=0,
        width=1000,
        height=1000,
        hud_to_chart=((1.0, 0.0), (0.0, 1.0)),
        hud_to_chart_t=(x0, y0),
    )


def test_build_tour_publishes_each_chart_region() -> None:
    sim = _sim()
    main = _region("main", 8, 0.0, 0.0)
    rinascita = _region("rinascita", 8, 5000.0, 0.0)
    steps = sim.build_tour([main, rinascita], ["main", "rinascita", "main"])
    assert [step.primary for step in steps] == ["main", "rinascita", "main"]
    assert steps[0].payload["region"] == "main"
    assert steps[1].payload["region"] == "rinascita"
    # Each payload mirrors the tracker shape expected by the overlay socket.
    for step in steps:
        payload = step.payload
        assert payload["state"] == "LOCKED"
        assert isinstance(payload["timestamp"], float)
        assert payload["matches"] == [
            {"region": step.primary, "x": payload["x"], "y": payload["y"]}
        ]


def test_build_tour_keeps_overworld_primary_for_overlapping_submaps() -> None:
    sim = _sim()
    main = _region("main", 8, 0.0, 0.0)
    sub = _region("tethys", 900, 0.0, 0.0)
    steps = sim.build_tour([main, sub], ["tethys"])
    assert steps[0].primary == "main"
    assert steps[0].matches == ["main", "tethys"]
    # The overlay picks payload.region; the alternate map remains in matches.
    assert steps[0].payload["region"] == "main"


def test_build_tour_rejects_unknown_region() -> None:
    sim = _sim()
    with pytest.raises(SystemExit):
        sim.build_tour([_region("main", 8, 0.0, 0.0)], ["atlantis"])
