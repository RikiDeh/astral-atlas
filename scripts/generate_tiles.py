#!/usr/bin/env python3
"""Generate Leaflet CRS.Simple tiles from a local map image.

The input map is user-supplied and must stay outside git (assets/ is ignored).
Example:
    python scripts/generate_tiles.py ~/maps/jinzhou.png -o web/public/tiles
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.tiles import TileError, build_tile_pyramid  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build a Leaflet tile pyramid from a world-map image.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("image", type=Path, help="Source map image (PNG/JPG/WebP)")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("web/public/tiles"),
        help="Tile output directory",
    )
    parser.add_argument("--tile-size", type=int, default=256)
    parser.add_argument(
        "--max-zoom",
        type=int,
        default=None,
        help="Highest zoom (default: fit native resolution)",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Manifest path (default: OUTPUT/tiles.json)",
    )
    parser.add_argument(
        "--include-transparent",
        action="store_true",
        help="Write fully transparent tiles too",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove a previous tile output before generating",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.clean and args.output.exists():
            if any(args.output.iterdir()) and not (args.output / "tiles.json").is_file():
                raise TileError(
                    f"refusing to clean {args.output}: it does not look like a tile directory"
                )
            shutil.rmtree(args.output)

        pyramid = build_tile_pyramid(
            source=args.image,
            out_dir=args.output,
            tile_size=args.tile_size,
            max_zoom=args.max_zoom,
            skip_transparent=not args.include_transparent,
            manifest_path=args.manifest,
        )
        manifest = args.manifest or (args.output / "tiles.json")
        print(f"tiles written to {args.output}")
        print(
            f"  map    : {pyramid.width}x{pyramid.height} px\n"
            f"  zoom   : {pyramid.min_zoom}..{pyramid.max_zoom} (tile {pyramid.tile_size})\n"
            f"  tiles  : {pyramid.tile_count}\n"
            f"  bounds : {pyramid.bounds()}\n"
            f"  manifest: {manifest}"
        )
        return 0
    except (TileError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
