#!/usr/bin/env python3
"""Smoke-test a capture backend and the calibrated ROI.

Examples:
    python scripts/capture_test.py --list
    python scripts/capture_test.py --frames 5 --save /tmp/wuwa_frame.png
    python scripts/capture_test.py --full --interval 0.5 --frames 3
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.capture import (  # noqa: E402
    CaptureError,
    available_backends,
    create_backend,
    detect_backend_name,
)
from tracker.config import AppConfig, ConfigError  # noqa: E402
from tracker.geometry import GeometryError, parse_region  # noqa: E402
from tracker.imageio import ImageIOError  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Capture a few frames and report latency.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument("--backend", default=None, help="auto, grim, mss, bettercam")
    parser.add_argument("--output", default=None, help="Monitor name for grim")
    parser.add_argument("--region", default=None, help="x,y,w,h (overrides calibration)")
    parser.add_argument("--full", action="store_true", help="Ignore calibration, grab full screen")
    parser.add_argument("--frames", type=int, default=10)
    parser.add_argument("--interval", type=float, default=0.2, help="Seconds between grabs")
    parser.add_argument("--save", type=Path, default=None, help="Save the last frame as PNG")
    parser.add_argument("--list", action="store_true", help="List backends and exit")
    return parser


def print_backends() -> None:
    print("backend availability:")
    for name, available in available_backends().items():
        status = "available" if available else "unavailable"
        print(f"  {name:<10} {status}")
    print(f"auto would choose: {detect_backend_name()}")


def choose_region(args: argparse.Namespace, backend, config: AppConfig | None):
    if args.full:
        return None
    if args.region:
        return parse_region(args.region)
    if config is not None and config.calibration is not None:
        screen = backend.screen_size()
        roi = config.calibration.resolve_roi(screen)
        print(
            "using calibrated ROI "
            f"x={roi.x} y={roi.y} w={roi.width} h={roi.height}"
        )
        return roi
    return None


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.list:
        print_backends()
        return 0

    try:
        config: AppConfig | None = None
        if args.config.is_file():
            config = AppConfig.load(args.config)
        elif args.config != Path("config.json"):
            raise ConfigError(f"config not found: {args.config}")

        requested = args.backend or (config.capture.backend if config else "auto")
        resolved = detect_backend_name() if requested == "auto" else requested
        options: dict[str, object] = {}
        if resolved == "grim" and args.output:
            options["output"] = args.output
        backend = create_backend(requested, **options)

        with backend:
            screen = backend.screen_size()
            print(f"backend: {resolved} | screen: {screen.width}x{screen.height}")
            region = choose_region(args, backend, config)
            if region is not None:
                backend.validate_region(region)
                print(
                    f"region : x={region.x} y={region.y} "
                    f"w={region.width} h={region.height}"
                )
            else:
                print("region : full screen")

            frames = max(1, args.frames)
            timings: list[float] = []
            last_frame = None
            started = time.perf_counter()
            for index in range(frames):
                grab_start = time.perf_counter()
                frame = backend.grab(region)
                grab_time = time.perf_counter() - grab_start
                timings.append(grab_time)
                last_frame = frame
                print(
                    f"  frame {index + 1:>2}/{frames}: {frame.width}x{frame.height} "
                    f"in {grab_time * 1000:.1f} ms"
                )
                elapsed = time.perf_counter() - grab_start
                if index < frames - 1:
                    time.sleep(max(0.0, args.interval - elapsed))
            total = time.perf_counter() - started

            if last_frame is None:
                raise CaptureError("no frames captured")
            if args.save is not None:
                last_frame.save(args.save)
                print(f"saved last frame to {args.save}")

        average = sum(timings) / len(timings)
        print(
            f"\nsummary: {len(timings)} frames | "
            f"min {min(timings) * 1000:.1f} ms | avg {average * 1000:.1f} ms | "
            f"max {max(timings) * 1000:.1f} ms | "
            f"grab-only {1 / average:.1f} FPS | loop {len(timings) / total:.1f} FPS"
        )
        return 0
    except (ConfigError, CaptureError, GeometryError, ImageIOError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
