#!/usr/bin/env python3
"""Calibrate the minimap ROI and bind it to the current screen resolution.

Examples:
    python scripts/calibrate_roi.py                       # drag ROI with GUI
    python scripts/calibrate_roi.py --roi "1590,40 260x260"
    python scripts/calibrate_roi.py --image shot.png --roi "1590,40 260x260"
    python scripts/calibrate_roi.py --roi ... --scale-ratio 2.5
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
    gui_available,
    select_roi_interactive,
)
from tracker.capture import (  # noqa: E402
    CaptureError,
    create_backend,
    detect_backend_name,
)
from tracker.config import (  # noqa: E402
    AppConfig,
    Calibration,
    CalibrationError,
    ConfigError,
)
from tracker.geometry import GeometryError, Region, Size, parse_region  # noqa: E402
from tracker.imageio import ImageIOError, read_image, write_image  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Calibrate the WuWa minimap ROI for the current screen.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument(
        "--backend",
        default=None,
        help="Capture backend override (auto, grim, mss, bettercam). Saved to config.",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Monitor output name for grim (e.g. eDP-1). Auto-detected when omitted.",
    )
    parser.add_argument(
        "--image",
        type=Path,
        default=None,
        help="Calibrate from an existing screenshot instead of capturing now.",
    )
    parser.add_argument(
        "--screenshot",
        type=Path,
        default=None,
        help="Save the captured screenshot for reference.",
    )
    parser.add_argument(
        "--roi",
        default=None,
        help="ROI as 'x,y,w,h' or 'x,y wxh'. Opens the GUI picker when omitted.",
    )
    parser.add_argument(
        "--scale-ratio",
        type=float,
        default=None,
        help="Manual scale: 1 minimap pixel = N world-map pixels.",
    )
    parser.add_argument(
        "--scale-source",
        choices=("manual", "auto", "two_point"),
        default=None,
        help="Where scale_ratio came from (default: manual).",
    )
    return parser


def capture_screenshot(args: argparse.Namespace, config: AppConfig):
    backend_name = args.backend or config.capture.backend
    resolved = detect_backend_name() if backend_name == "auto" else backend_name
    options: dict[str, object] = {}
    if resolved == "grim" and args.output:
        options["output"] = args.output
    backend = create_backend(backend_name, **options)
    print(f"capturing full screen with backend '{resolved}'...")
    with backend:
        frame = backend.grab(None)
    return frame.image, frame.size


def resolve_roi(args: argparse.Namespace, image, screen: Size) -> Region:
    if args.roi:
        region = parse_region(args.roi)
    else:
        if not gui_available():
            raise CalibrationToolError(
                "no GUI available; pass --roi 'x,y,w,h' (or use --image with --roi)"
            )
        print("drag a rectangle around the minimap, then press ENTER/SPACE...")
        region = select_roi_interactive(image, "WuWa minimap ROI")
    if region.right > screen.width or region.bottom > screen.height:
        raise GeometryError(
            f"ROI {region.to_dict()} does not fit in {screen.width}x{screen.height}"
        )
    return region


def previous_scale(
    config: AppConfig, screen: Size, roi: Region
) -> tuple[float | None, str | None, tuple[float, float] | None]:
    """Keep a scale measured earlier unless the caller overrides it."""
    calibration = config.calibration
    if calibration is None or calibration.scale_ratio is None:
        return None, None, None
    same_roi = calibration.screen == screen and calibration.roi_px == roi
    return (
        calibration.scale_ratio,
        calibration.scale_source,
        calibration.scale_offset if same_roi else None,
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = AppConfig.load_or_default(args.config)

        if args.image is not None:
            image = read_image(args.image)
            screen = Size(width=image.shape[1], height=image.shape[0])
            print(f"using screenshot {args.image} ({screen.width}x{screen.height})")
            if args.backend:
                print("note: --backend is ignored when --image is used")
        else:
            image, screen = capture_screenshot(args, config)
            print(f"captured {screen.width}x{screen.height}")

        if args.screenshot is not None:
            write_image(args.screenshot, image)
            print(f"screenshot saved to {args.screenshot}")

        roi = resolve_roi(args, image, screen)

        scale = args.scale_ratio
        source = args.scale_source
        offset: tuple[float, float] | None = None
        if scale is not None:
            if source is None:
                source = "manual"
                print("note: --scale-source defaults to 'manual'")
        else:
            if source is not None:
                raise CalibrationError("--scale-source requires --scale-ratio")
            scale, source, offset = previous_scale(config, screen, roi)
            if scale is not None:
                print(f"keeping previous scale_ratio={scale} ({source})")

        calibration = Calibration.create(
            roi=roi,
            screen=screen,
            scale_ratio=scale,
            scale_source=source,
            scale_offset=offset,
        )
        config.calibration = calibration
        if args.backend:
            config.capture.backend = args.backend.strip().lower()
        saved_path = config.save(args.config)

        print(f"\ncalibration saved to {saved_path}")
        print(f"  screen : {screen.width}x{screen.height}")
        print(
            "  ROI    : "
            f"x={roi.x} y={roi.y} w={roi.width} h={roi.height}"
        )
        ratio = calibration.roi_ratio
        print(
            "  ratio  : "
            f"x={ratio.x:.6f} y={ratio.y:.6f} "
            f"w={ratio.width:.6f} h={ratio.height:.6f}"
        )
        if calibration.scale_ratio is None:
            print("  scale  : not set (run calibrate_scale.py or pass --scale-ratio)")
        else:
            print(f"  scale  : {calibration.scale_ratio:.4f} ({calibration.scale_source})")
        print("\nnext: python scripts/capture_test.py")
        return 0
    except (ConfigError, CaptureError, CalibrationToolError, GeometryError, ImageIOError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
