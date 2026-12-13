#!/usr/bin/env python3
"""Preprocess a local world map for CV (grayscale / CLAHE / edge variants).

Uses the exact same pipeline that Phase 3 will apply to minimap crops
(PRD FR-3a). Output goes to assets/cv/ which is git-ignored.

Example:
    python scripts/prepare_cv_map.py ~/maps/jinzhou.png
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.imageio import ImageIOError  # noqa: E402
from tracker.preprocess import (  # noqa: E402
    MODES,
    PreprocessParams,
    save_preprocessed_map,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate CV-ready map variants with the shared preprocessing pipeline.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("image", type=Path, help="Source world-map image")
    parser.add_argument("-o", "--output", type=Path, default=Path("assets/cv"))
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=MODES,
        default=list(MODES),
        help="Preprocessing variants to generate",
    )
    parser.add_argument(
        "--global-downscale",
        type=float,
        default=0.5,
        help="Downscale factor for the ORB global-search variants",
    )
    parser.add_argument(
        "--no-global",
        action="store_true",
        help="Skip the downscaled global-search variants",
    )
    parser.add_argument("--clahe-clip", type=float, default=2.0)
    parser.add_argument("--clahe-grid", type=int, default=8)
    parser.add_argument("--canny-low", type=int, default=50)
    parser.add_argument("--canny-high", type=int, default=150)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        params = PreprocessParams(
            clahe_clip_limit=args.clahe_clip,
            clahe_tile_grid=args.clahe_grid,
            canny_low=args.canny_low,
            canny_high=args.canny_high,
        )
        outputs = save_preprocessed_map(
            image_path=args.image,
            out_dir=args.output,
            modes=tuple(args.modes),
            params=params,
            global_downscale=None if args.no_global else args.global_downscale,
        )
        print(f"preprocessed map written to {args.output}")
        for key, path in outputs.items():
            print(f"  {key:<12} {path}")
        return 0
    except (ImageIOError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
