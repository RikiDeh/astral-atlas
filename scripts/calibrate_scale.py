#!/usr/bin/env python3
"""Fallback scale calibration from two matching landmarks (PRD FR-5b).

Mark the same two landmarks on a minimap crop and on the world map, then this
tool computes ``scale_ratio`` (minimap px -> map px) and the offset, and saves
both into config.json.

Example:
    python scripts/calibrate_scale.py \
        --minimap assets/calibration/minimap.png \
        --map assets/maps/jinzhou.png \
        --minimap-a 80,120 --minimap-b 180,90 \
        --map-a 2400,1500 --map-b 3100,1200
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.calibration import (  # noqa: E402
    CalibrationToolError,
    compute_scale_from_points,
    gui_available,
    pick_points_interactive,
)
from tracker.config import AppConfig, ConfigError  # noqa: E402
from tracker.imageio import ImageIOError, read_image  # noqa: E402

Point = tuple[float, float]


def parse_point(value: str) -> Point:
    parts = value.replace("x", ",").replace(" ", ",").split(",")
    parts = [part for part in parts if part != ""]
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"expected 'x,y', got {value!r}")
    try:
        return float(parts[0]), float(parts[1])
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"point values must be numbers: {value!r}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compute scale_ratio from two landmarks on minimap and map.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument("--minimap", type=Path, required=True, help="Minimap ROI crop image")
    parser.add_argument("--map", type=Path, required=True, help="World map image")
    parser.add_argument("--minimap-a", type=parse_point, default=None)
    parser.add_argument("--minimap-b", type=parse_point, default=None)
    parser.add_argument("--map-a", type=parse_point, default=None)
    parser.add_argument("--map-b", type=parse_point, default=None)
    return parser


def collect_points(args: argparse.Namespace) -> tuple[Point, Point, Point, Point]:
    provided = [args.minimap_a, args.minimap_b, args.map_a, args.map_b]
    if all(point is not None for point in provided):
        return args.minimap_a, args.minimap_b, args.map_a, args.map_b
    if any(point is not None for point in provided):
        raise CalibrationToolError(
            "pass all four points or none (GUI mode); partial points are ambiguous"
        )
    if not gui_available():
        raise CalibrationToolError(
            "no GUI; pass --minimap-a/--minimap-b/--map-a/--map-b"
        )

    print("minimap: click the same landmark A, then landmark B")
    minimap_image = read_image(args.minimap)
    mini_a, mini_b = pick_points_interactive(
        minimap_image, count=2, title="Minimap landmarks (A then B)"
    )

    print("world map: click landmark A, then landmark B (same order)")
    map_image = read_image(args.map)
    map_a, map_b = pick_points_interactive(
        map_image, count=2, title="World map landmarks (A then B)"
    )
    return mini_a, mini_b, map_a, map_b


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if not args.config.is_file():
            raise ConfigError(
                f"config not found: {args.config}; run scripts/calibrate_roi.py first"
            )
        config = AppConfig.load(args.config)
        config.require_calibration()

        minimap_a, minimap_b, map_a, map_b = collect_points(args)
        result = compute_scale_from_points(minimap_a, minimap_b, map_a, map_b)

        calibration = config.calibration
        assert calibration is not None
        config.calibration = calibration.with_scale(
            result.scale, "two_point", result.offset
        )
        saved_path = config.save(args.config)

        print(f"\nscale calibration saved to {saved_path}")
        print(f"  scale_ratio : {result.scale:.6f}")
        print(f"  map offset  : x={result.offset_x:.2f} y={result.offset_y:.2f}")
        print(
            "  check       : minimap A -> "
            f"{result.map_point(minimap_a)[0]:.2f},"
            f"{result.map_point(minimap_a)[1]:.2f} (expected {map_a[0]:.2f},{map_a[1]:.2f})"
        )
        return 0
    except (ConfigError, CalibrationToolError, ImageIOError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
