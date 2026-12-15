#!/usr/bin/env python3
"""Build per-region web assets (tile pyramid + markers + region index).

Turns ``assets/maps/<region>.png`` into browser-ready Leaflet tiles under
``web/public/tiles/<region>/`` and copies ``<region>_markers.json`` to
``web/public/markers/<region>.json``. A small ``web/public/regions.json`` lists
what is available for the UI region selector.

Examples:
    python scripts/build_web_regions.py --regions mengzhou,jinzhou
    python scripts/build_web_regions.py --all-overworld
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.coordinates import RegionMeta, load_overworld_regions  # noqa: E402
from tracker.tiles import build_tile_pyramid  # noqa: E402


def _load_all_regions(maps_dir: Path) -> list[RegionMeta]:
    regions: list[RegionMeta] = []
    for path in sorted(maps_dir.glob("*_meta.json")):
        try:
            regions.append(RegionMeta.from_file(path))
        except (KeyError, ValueError, OSError):
            continue
    return regions


def build_region(region: str, maps_dir: Path, out_dir: Path) -> dict:
    source = maps_dir / f"{region}.png"
    meta_path = maps_dir / f"{region}_meta.json"
    if not source.is_file():
        raise SystemExit(f"missing map image: {source}")

    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    tile_dir = out_dir / "tiles" / region
    started = time.perf_counter()
    pyramid = build_tile_pyramid(
        source,
        tile_dir,
        tile_size=256,
        manifest_path=tile_dir / "tiles.json",
    )
    elapsed = time.perf_counter() - started

    markers_src = maps_dir / f"{region}_markers.json"
    marker_count = 0
    if markers_src.is_file():
        marker_out = out_dir / "markers" / f"{region}.json"
        marker_out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(markers_src, marker_out)
        try:
            marker_count = len(json.loads(marker_out.read_text(encoding="utf-8")))
        except (ValueError, OSError):
            marker_count = 0

    print(
        f"  {region:14} {pyramid.width}x{pyramid.height} z0-{pyramid.max_zoom} "
        f"{pyramid.tile_count} tiles, {marker_count} markers ({elapsed:.1f}s)"
    )
    return {
        "region": region,
        "frame": int(meta.get("frame", 0)),
        "width": pyramid.width,
        "height": pyramid.height,
        "maxZoom": pyramid.max_zoom,
        "tileCount": pyramid.tile_count,
        "minZoom": 0,
        "tilesPath": f"/tiles/{region}/{{z}}/{{x}}/{{y}}.png",
        "markersPath": f"/markers/{region}.json" if markers_src.is_file() else None,
        "markerCount": marker_count,
    }


def write_index(out_dir: Path, entries: list[dict]) -> None:
    index = {"regions": sorted(entries, key=lambda item: item["region"])}
    path = out_dir / "regions.json"
    path.write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)} ({len(entries)} regions)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--maps-dir", type=Path, default=ROOT / "assets" / "maps")
    parser.add_argument("--out", type=Path, default=ROOT / "web" / "public")
    parser.add_argument("--regions", default="", help="Comma-separated region ids")
    parser.add_argument("--all-overworld", action="store_true")
    parser.add_argument(
        "--all",
        action="store_true",
        help="Every region except the giant combined 'overworld' master",
    )
    args = parser.parse_args(argv)

    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.all_overworld:
        region_ids = [meta.region for meta in load_overworld_regions(args.maps_dir)]
    elif args.all:
        region_ids = [
            meta.region
            for meta in _load_all_regions(args.maps_dir)
            if meta.region != "overworld"
        ]
    else:
        region_ids = [part.strip() for part in args.regions.split(",") if part.strip()]
    if not region_ids:
        raise SystemExit("no regions: pass --regions a,b or --all-overworld")

    # Merge with any existing index so building incrementally keeps old regions.
    index_path = out_dir / "regions.json"
    existing: dict[str, dict] = {}
    if index_path.is_file():
        try:
            for item in json.loads(index_path.read_text(encoding="utf-8")).get("regions", []):
                existing[item["region"]] = item
        except (ValueError, OSError):
            existing = {}

    for region in region_ids:
        print(f"building {region}…")
        existing[region] = build_region(region, args.maps_dir, out_dir)

    write_index(out_dir, list(existing.values()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
