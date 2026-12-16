#!/usr/bin/env python3
"""Build browser-ready web maps (tile pyramids + markers + map index).

Final maps are grouped like a normal interactive world map:

* **Huanglong** — Jinzhou + Mengzhou stitched into one large canvas.
* **Rinascita** — Ragunna + Septimont stitched into one large canvas.
* **Frostlands Surface**, **Black Shores** and the layered sub-maps (Lahai Roi,
  Dimmr Plains, Vault Underground, Avinoleum, Fabricatorium of the Deep, Tethys'
  Deep, Time Rift Ruins, Mengshu Tianluo) stay separate.

Source maps in ``assets/maps/<region>.png`` stay untouched (the coordinate
tracker resolves against them); combined canvases are cached in
``assets/maps/unified/``. Each entry in ``web/public/regions.json`` carries
``members`` with pixel offsets so the UI can place a tracker match from any
member region on the combined canvas.

Examples:
    python scripts/build_web_regions.py --all
    python scripts/build_web_regions.py --regions huanglong,lahai
    python scripts/build_web_regions.py --regions huanglong --refresh
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.tiles import build_tile_pyramid  # noqa: E402

Image.MAX_IMAGE_PIXELS = None

TILE_SIZE = 1024
OCEAN_RGB = (4, 38, 52)
IMAGERY_MIN_BYTES = 100_000  # Kuro placeholder tiles are ~22-56 KB

# Ordered UI catalog. Overworld regions that share the frame-8 tile grid are
# combined per continent; layered/sub-map scenes use their own local grid and
# stay separate.
MAP_CATALOG: list[dict[str, Any]] = [
    # Ordered like the official world map: Huanglong, Black Shores, Rinascita,
    # Roy Icefield. Within a continent the overworld comes first, then its
    # layered sub-maps.
    {
        "id": "huanglong",
        "label": "Huanglong",
        "group": "Huanglong",
        "kind": "overworld",
        "members": ["jinzhou", "mengzhou"],
    },
    {
        "id": "mengshutianluo",
        "label": "Mengshu Tianluo",
        "group": "Huanglong",
        "kind": "subworld",
        "members": ["mengshutianluo"],
    },
    {
        "id": "blackshores",
        "label": "Black Shores",
        "group": "Black Shores",
        "kind": "overworld",
        "members": ["blackshores"],
    },
    {
        "id": "tethys",
        "label": "Tethys' Deep",
        "group": "Black Shores",
        "kind": "subworld",
        "members": ["tethys"],
    },
    {
        "id": "timeriftruins",
        "label": "Time Rift Ruins",
        "group": "Black Shores",
        "kind": "subworld",
        "members": ["timeriftruins"],
    },
    {
        "id": "rinascita",
        "label": "Rinascita",
        "group": "Rinascita",
        "kind": "overworld",
        "members": ["laguna", "qiqiu"],
    },
    {
        "id": "lowervault",
        "label": "Vault Underground",
        "group": "Rinascita",
        "kind": "subworld",
        "members": ["lowervault"],
    },
    {
        "id": "avinoleum",
        "label": "Avinoleum",
        "group": "Rinascita",
        "kind": "subworld",
        "members": ["avinoleum"],
    },
    {
        "id": "fabricatorium",
        "label": "Fabricatorium of the Deep",
        "group": "Rinascita",
        "kind": "subworld",
        "members": ["fabricatorium"],
    },
    {
        "id": "roysurface",
        "label": "Frostlands Surface",
        "group": "Roy Icefield",
        "kind": "overworld",
        "members": ["roysurface"],
    },
    {
        "id": "lahai",
        "label": "Lahai Roi",
        "group": "Roy Icefield",
        "kind": "subworld",
        "members": ["lahai"],
    },
    {
        "id": "darkplain",
        "label": "Dimmr Plains",
        "group": "Roy Icefield",
        "kind": "subworld",
        "members": ["darkplain"],
    },
]

CATALOG_BY_ID: dict[str, dict[str, Any]] = {entry["id"]: entry for entry in MAP_CATALOG}
MEMBER_ALIASES: dict[str, str] = {}
for _entry in MAP_CATALOG:
    for _member in _entry["members"]:
        MEMBER_ALIASES.setdefault(_member, _entry["id"])


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_meta(maps_dir: Path, region: str) -> dict[str, Any]:
    path = maps_dir / f"{region}_meta.json"
    if not path.is_file():
        raise SystemExit(f"missing region manifest: {path}")
    return _read_json(path)


def _combined_bounds(metas: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "minX": min(int(meta["minX"]) for meta in metas),
        "maxX": max(int(meta["maxX"]) for meta in metas),
        "minY": min(int(meta["minY"]) for meta in metas),
        "maxY": max(int(meta["maxY"]) for meta in metas),
    }


def _stitch_cached_tiles(
    frame: int,
    bounds: dict[str, int],
    cache_dir: Path,
    out_image: Path,
) -> tuple[int, int, int]:
    """Stitch valid cached Kuro tiles in the combined tile bounds."""
    min_x, max_x = bounds["minX"], bounds["maxX"]
    min_y, max_y = bounds["minY"], bounds["maxY"]
    width = (max_x - min_x + 1) * TILE_SIZE
    height = (max_y - min_y + 1) * TILE_SIZE
    canvas = Image.new("RGB", (width, height), OCEAN_RGB)
    tile_dir = cache_dir / "tiles" / str(frame)
    valid = 0
    for tx in range(min_x, max_x + 1):
        for ty in range(min_y, max_y + 1):
            path = tile_dir / f"{frame}_{tx}_{ty}.png"
            if not path.is_file() or path.stat().st_size < IMAGERY_MIN_BYTES:
                continue
            with Image.open(path) as tile_img:
                arr = np.array(tile_img.convert("RGBA"))
            black_pad = (arr[:, :, 3] > 0) & (
                arr[:, :, 0].astype(np.uint16)
                + arr[:, :, 1].astype(np.uint16)
                + arr[:, :, 2].astype(np.uint16)
                <= 10
            )
            arr[black_pad, 0] = OCEAN_RGB[0]
            arr[black_pad, 1] = OCEAN_RGB[1]
            arr[black_pad, 2] = OCEAN_RGB[2]
            tile_rgba = Image.fromarray(arr, mode="RGBA")
            px = (tx - min_x) * TILE_SIZE
            py = (max_y - ty) * TILE_SIZE
            canvas.paste(tile_rgba, (px, py), tile_rgba)
            valid += 1
    if valid == 0:
        raise SystemExit(
            f"no cached imagery tiles for frame {frame} in {tile_dir}; "
            "run scripts/import_kuro_assets.py --region all first"
        )
    out_image.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_image, format="PNG", compress_level=3)
    return width, height, valid


def _merge_members(
    entry: dict[str, Any],
    maps_dir: Path,
    refresh: bool,
    cache_dir: Path,
) -> dict[str, Any]:
    """Build (or reuse) the unified PNG/markers/meta for a multi-member map."""
    region_id = entry["id"]
    member_ids: list[str] = entry["members"]
    metas = {member: _load_meta(maps_dir, member) for member in member_ids}
    frames = {int(meta.get("frame", 0)) for meta in metas.values()}
    if len(frames) != 1:
        raise SystemExit(f"{region_id}: members span multiple frames: {sorted(frames)}")
    frame = frames.pop()
    bounds = _combined_bounds(list(metas.values()))
    offsets = [
        {
            "region": member,
            "offsetX": (int(metas[member]["minX"]) - bounds["minX"]) * TILE_SIZE,
            "offsetY": (bounds["maxY"] - int(metas[member]["maxY"])) * TILE_SIZE,
        }
        for member in member_ids
    ]

    unified_dir = maps_dir / "unified"
    out_png = unified_dir / f"{region_id}.png"
    out_markers = unified_dir / f"{region_id}_markers.json"
    out_meta = unified_dir / f"{region_id}_meta.json"

    expected_meta = {
        "region": region_id,
        "frame": frame,
        "width": (bounds["maxX"] - bounds["minX"] + 1) * TILE_SIZE,
        "height": (bounds["maxY"] - bounds["minY"] + 1) * TILE_SIZE,
        **bounds,
    }

    def _up_to_date() -> bool:
        if refresh or not out_png.is_file() or not out_markers.is_file() or not out_meta.is_file():
            return False
        try:
            existing = _read_json(out_meta)
        except (ValueError, OSError):
            return False
        for key, value in expected_meta.items():
            if existing.get(key) != value:
                return False
        if existing.get("members") != offsets:
            return False
        built_at = min(out_png.stat().st_mtime, out_markers.stat().st_mtime, out_meta.stat().st_mtime)
        for member in member_ids:
            source_markers = maps_dir / f"{member}_markers.json"
            source_meta = maps_dir / f"{member}_meta.json"
            for source in (source_markers, source_meta):
                if source.is_file() and source.stat().st_mtime > built_at:
                    return False
        return True

    if _up_to_date():
        return {
            "image": out_png,
            "markers": out_markers,
            "meta": _read_json(out_meta),
            "members": offsets,
        }

    started = time.perf_counter()
    width, height, valid_tiles = _stitch_cached_tiles(frame, bounds, cache_dir, out_png)

    merged: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for offset in offsets:
        member = offset["region"]
        source_path = maps_dir / f"{member}_markers.json"
        if not source_path.is_file():
            continue
        for marker in _read_json(source_path):
            marker_id = str(marker.get("id") or f"{member}-{len(merged)}")
            if marker_id in seen_ids:
                continue
            seen_ids.add(marker_id)
            exported = dict(marker)
            exported["id"] = marker_id
            exported["x"] = round(float(marker["x"]) + offset["offsetX"], 2)
            exported["y"] = round(float(marker["y"]) + offset["offsetY"], 2)
            merged.append(exported)

    out_markers.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    meta = {
        **expected_meta,
        "resourceVersion": metas[member_ids[0]].get("resourceVersion", ""),
        "markerCount": len(merged),
        "validTiles": valid_tiles,
        "members": offsets,
        "unified": True,
    }
    out_meta.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    elapsed = time.perf_counter() - started
    print(
        f"  merged {region_id}: {', '.join(member_ids)} -> "
        f"{width}x{height}, {valid_tiles} tiles, {len(merged)} markers ({elapsed:.1f}s)"
    )
    return {"image": out_png, "markers": out_markers, "meta": meta, "members": offsets}


def build_region(
    entry: dict[str, Any],
    maps_dir: Path,
    cache_dir: Path,
    out_dir: Path,
    *,
    refresh: bool = False,
) -> dict[str, Any]:
    region_id = entry["id"]
    member_ids: list[str] = entry["members"]
    if len(member_ids) > 1:
        merged = _merge_members(entry, maps_dir, refresh, cache_dir)
        source: Path = merged["image"]
        markers_src: Path = merged["markers"]
        meta: dict[str, Any] = merged["meta"]
        members = merged["members"]
    else:
        source = maps_dir / f"{member_ids[0]}.png"
        if not source.is_file():
            raise SystemExit(f"missing map image: {source}")
        meta = _load_meta(maps_dir, member_ids[0])
        markers_src = maps_dir / f"{member_ids[0]}_markers.json"
        members = [{"region": member_ids[0], "offsetX": 0, "offsetY": 0}]

    tile_dir = out_dir / "tiles" / region_id
    if tile_dir.exists():
        shutil.rmtree(tile_dir)
    started = time.perf_counter()
    pyramid = build_tile_pyramid(
        source,
        tile_dir,
        tile_size=256,
        manifest_path=tile_dir / "tiles.json",
    )
    elapsed = time.perf_counter() - started

    marker_count = 0
    marker_out = out_dir / "markers" / f"{region_id}.json"
    if markers_src.is_file():
        marker_out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(markers_src, marker_out)
        try:
            marker_count = len(_read_json(marker_out))
        except (ValueError, OSError):
            marker_count = 0
    elif marker_out.exists():
        marker_out.unlink()

    print(
        f"  {region_id:14} {entry['label']:<28} {pyramid.width}x{pyramid.height} "
        f"z0-{pyramid.max_zoom} {pyramid.tile_count} tiles, {marker_count} markers "
        f"({elapsed:.1f}s)"
    )
    return {
        "region": region_id,
        "label": entry["label"],
        "group": entry["group"],
        "kind": entry.get("kind", "overworld"),
        "frame": int(meta.get("frame", 0)),
        "width": pyramid.width,
        "height": pyramid.height,
        "maxZoom": pyramid.max_zoom,
        "tileCount": pyramid.tile_count,
        "minZoom": 0,
        "tilesPath": f"/tiles/{region_id}/{{z}}/{{x}}/{{y}}.png",
        "markersPath": f"/markers/{region_id}.json" if markers_src.is_file() else None,
        "markerCount": marker_count,
        "members": members,
    }


def write_index(out_dir: Path, entries: list[dict[str, Any]], *, replace: bool) -> None:
    path = out_dir / "regions.json"
    if replace:
        ordered = [entry for entry in entries]
    else:
        existing: dict[str, dict[str, Any]] = {}
        if path.is_file():
            try:
                for item in _read_json(path).get("regions", []):
                    existing[item["region"]] = item
            except (ValueError, OSError):
                existing = {}
        for entry in entries:
            existing[entry["region"]] = entry
        catalog_order = {entry["id"]: index for index, entry in enumerate(MAP_CATALOG)}
        ordered = sorted(
            existing.values(),
            key=lambda item: (catalog_order.get(item["region"], len(catalog_order)), item["region"]),
        )
    index = {"regions": ordered}
    path.write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)} ({len(ordered)} maps)")


def _prune_merged_sources(out_dir: Path) -> None:
    """Remove tiles/markers for source regions now folded into a big map."""
    final_ids = {entry["id"] for entry in MAP_CATALOG}
    for entry in MAP_CATALOG:
        for member in entry["members"]:
            if member in final_ids or member not in MEMBER_ALIASES:
                continue
            tile_dir = out_dir / "tiles" / member
            if tile_dir.exists() and member != entry["id"]:
                shutil.rmtree(tile_dir, ignore_errors=True)
            marker_file = out_dir / "markers" / f"{member}.json"
            if marker_file.exists() and member != entry["id"]:
                marker_file.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--maps-dir", type=Path, default=ROOT / "assets" / "maps")
    parser.add_argument("--cache-dir", type=Path, default=ROOT / "assets" / "kuro_cache")
    parser.add_argument("--out", type=Path, default=ROOT / "web" / "public")
    parser.add_argument(
        "--regions",
        default="",
        help="Comma-separated map ids from the catalog (source names like jinzhou map to their group)",
    )
    parser.add_argument("--all", action="store_true", help="Build every final map in the catalog")
    parser.add_argument(
        "--all-overworld",
        action="store_true",
        help="Deprecated alias for --all (now includes layered maps too)",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Rebuild combined Huanglong/Rinascita canvases from cached tiles",
    )
    args = parser.parse_args(argv)

    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    build_all = args.all or args.all_overworld

    if build_all:
        entries = list(MAP_CATALOG)
    else:
        requested = [part.strip() for part in args.regions.split(",") if part.strip()]
        if not requested:
            raise SystemExit(
                "no maps: pass --all or --regions huanglong,lahai "
                f"(available: {', '.join(CATALOG_BY_ID)})"
            )
        entries = []
        seen: set[str] = set()
        for name in requested:
            catalog_id = MEMBER_ALIASES.get(name, name)
            if catalog_id not in CATALOG_BY_ID:
                raise SystemExit(
                    f"unknown map '{name}'. Available: {', '.join(CATALOG_BY_ID)}"
                )
            if catalog_id in seen:
                continue
            seen.add(catalog_id)
            entries.append(CATALOG_BY_ID[catalog_id])

    built: list[dict[str, Any]] = []
    for entry in entries:
        print(f"building {entry['id']}…")
        built.append(
            build_region(
                entry,
                args.maps_dir,
                args.cache_dir,
                out_dir,
                refresh=args.refresh,
            )
        )

    write_index(out_dir, built, replace=build_all)
    if build_all:
        _prune_merged_sources(out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
