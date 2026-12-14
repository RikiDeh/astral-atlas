#!/usr/bin/env python3
"""Probe the CV matcher on a screenshot + map image.

Baseline on the Phase 0 assets (scale 1.64):
    python scripts/match_probe.py --scale 1.64
    -> center (1024, 750), score ~0.63

Debug overlay:
    python scripts/match_probe.py --scale 1.64 --debug-out /tmp/match.png
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.config import AppConfig, ConfigError, TrackingConfig  # noqa: E402
from tracker.cv import MapMatcher, MatchingError  # noqa: E402
from tracker.geometry import GeometryError, parse_region  # noqa: E402
from tracker.imageio import ImageIOError, read_image, write_image  # noqa: E402


def parse_point(value: str) -> tuple[float, float]:
    parts = [part for part in value.replace("x", ",").replace(" ", ",").split(",") if part]
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"expected 'x,y', got {value!r}")
    try:
        return float(parts[0]), float(parts[1])
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"point must be numeric: {value!r}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run masked template matching on a screenshot.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--screen", type=Path, default=Path("assets/sample_screen.png"))
    parser.add_argument("--map", type=Path, default=Path("assets/sample_map_zoom_in.png"))
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument("--roi", default=None, help="Override ROI x,y,w,h")
    parser.add_argument(
        "--scale",
        type=float,
        default=None,
        help="Override scale_ratio from config",
    )
    parser.add_argument(
        "--local-from",
        type=parse_point,
        default=None,
        help="Run local tracking around this map coordinate",
    )
    parser.add_argument("--radius", type=float, default=180.0)
    parser.add_argument("--debug-out", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    return parser


def resolve_settings(args: argparse.Namespace):
    tracking = TrackingConfig()
    config: AppConfig | None = None
    if args.config.is_file():
        config = AppConfig.load(args.config)
        tracking = config.tracking
    if args.roi:
        roi = parse_region(args.roi)
    elif config is not None and config.calibration is not None:
        roi = config.calibration.roi_px
    else:
        raise ConfigError("no ROI: pass --roi or calibrate with scripts/calibrate_roi.py")
    if args.scale is not None:
        scale = args.scale
    elif config is not None and config.calibration is not None:
        scale = config.calibration.require_scale()
    else:
        raise ConfigError("no scale: pass --scale or run calibrate_scale.py")
    return tracking, roi, float(scale)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        tracking, roi, scale = resolve_settings(args)
        screen = read_image(args.screen)
        map_image = read_image(args.map)
        if roi.right > screen.shape[1] or roi.bottom > screen.shape[0]:
            raise GeometryError(f"ROI {roi.to_dict()} is outside {args.screen}")
        crop = screen[roi.y : roi.bottom, roi.x : roi.right]

        start = time.perf_counter()
        matcher = MapMatcher(
            map_image=map_image,
            scale_ratio=scale,
            mask_inner_radius=tracking.mask_inner_radius,
            mask_outer_radius=tracking.mask_outer_radius,
        )
        init_time = time.perf_counter() - start
        start = time.perf_counter()
        if args.local_from is not None:
            result = matcher.local_track(crop, args.local_from, args.radius)
        else:
            result = matcher.global_search(crop)
        match_time = time.perf_counter() - start

        summary = {
            "screen": str(args.screen),
            "map": str(args.map),
            "roi": roi.to_dict(),
            "scale": scale,
            "match": result.to_dict(),
            "threshold": tracking.confidence_threshold,
            "lock_ok": result.confidence >= tracking.confidence_threshold,
            "map_init_ms": round(init_time * 1000, 1),
            "match_ms": round(match_time * 1000, 1),
        }
        if args.debug_out is not None:
            overlay = map_image.copy()
            x0 = int(round(result.x - result.template_width / 2))
            y0 = int(round(result.y - result.template_height / 2))
            cv2.rectangle(
                overlay,
                (x0, y0),
                (x0 + result.template_width, y0 + result.template_height),
                (0, 220, 255),
                3,
            )
            center = (int(round(result.x)), int(round(result.y)))
            cv2.drawMarker(overlay, center, (0, 0, 255), cv2.MARKER_CROSS, 30, 3)
            cv2.putText(
                overlay,
                f"{result.confidence:.3f} @ {result.x:.1f},{result.y:.1f} "
                f"scale={result.scale:.3f}",
                (max(10, x0 - 10), max(30, y0 - 12)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (0, 220, 255),
                2,
                cv2.LINE_AA,
            )
            write_image(args.debug_out, overlay)
            summary["debug_out"] = str(args.debug_out)

        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(f"scale       : {result.scale:.4f}")
            print(f"center      : x={result.x:.2f} y={result.y:.2f}")
            print(f"confidence  : {result.confidence:.4f} ({result.stage})")
            print(f"threshold   : {tracking.confidence_threshold:.2f}")
            print(f"lock        : {'OK' if summary['lock_ok'] else 'LOW'}")
            print(f"timing      : map init {summary['map_init_ms']} ms, match {summary['match_ms']} ms")
            if args.debug_out is not None:
                print(f"debug       : {args.debug_out}")
        return 0
    except (
        ConfigError,
        GeometryError,
        ImageIOError,
        MatchingError,
        FileNotFoundError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
