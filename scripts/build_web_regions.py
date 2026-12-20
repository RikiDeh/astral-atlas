#!/usr/bin/env python3
"""Build browser-ready web maps from the appsample cache.

The appsample interactive map ships 15 charts (Huanglong / Tethys' Deep /
Rinascita / Riccioli Islands / ... / Simulacrum Nexus).  Their high-resolution
charts were stitched from the max-zoom tiles and aligned to the game's HUD
world coordinates by ``scripts/align_appsample_regions.py``.  This script turns
that cache into everything the web UI and tracker need:

* ``web/public/tiles/<slug>/...``  - Leaflet XYZ tile pyramids
* ``web/public/markers/<slug>.json`` - markers in chart pixels (appsamples names,
  types and icons)
* ``web/public/regions.json`` - the 15-map catalog with each chart's
  ``hudToChart`` affine transform and member list
* ``assets/appsample_cache/maps/<slug>_meta.json`` + ``<slug>_mask.png`` -
  tracker manifests used to resolve HUD coordinates against applesample charts

Examples:
    python scripts/build_web_regions.py --all
    python scripts/build_web_regions.py --regions main,lahai
    python scripts/build_web_regions.py --all --skip-tiles
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.tiles import TILE_FORMATS, build_tile_pyramid  # noqa: E402

Image.MAX_IMAGE_PIXELS = None

#: Public appsample CDN serving one PNG per marker type (``markers-v1``).
MARKER_ICON_BASE = "https://game-cdn.appsample.com/ww/markers-v1"
MARKER_ICON_HEADERS = {"User-Agent": "Mozilla/5.0 (wuwa-live-map asset builder)"}

CACHE = ROOT / "assets" / "appsample_cache"
CHARTS = CACHE / "charts"
ALIGNMENTS = CACHE / "alignments_regions.json"
MARKERS_SOURCE = CACHE / "markers.json"
REGION_NAMES = CACHE / "region_names.json"
MAP_CATEGORIES = CACHE / "map_categories.json"
LEGACY_MAPS = ROOT / "assets" / "maps"
CALIBRATIONS = ROOT / "assets" / "kuro_cache" / "scene-calibrations.json"

# Legacy Kuro tile grid scale (1024 px per 850 world units). The IMAO
# per-scene calibrations measure the real in-game scale, which differs from
# this constant by a few tenths of a percent (up to ~2 m per 1000 units on
# Mengshu Tianluo). The builder folds that correction into the chart affine.
LEGACY_PX_PER_HUD = 1024.0 / 850.0

MASK_SIZE = 256
MASK_THRESHOLD = 12  # chart background around tiles is pure black (max <= 10)

# Tiles ship as WebP: same look at ~12% of the PNG bytes, and every browser we
# support decodes it. Override with ``--tile-format png`` when needed.
TILE_FORMAT = "webp"

# Ordered UI catalog: the exact appsample map list and labels.
# slug -> (mid, kind)
CATALOG: list[tuple[str, int, str]] = [
    ("main", 1, "overworld"),
    ("tethys", 2, "subworld"),
    ("rinascita", 3, "overworld"),
    ("riccioli", 4, "overworld"),
    ("vault", 5, "subworld"),
    ("beohr", 6, "overworld"),
    ("avinoleum", 7, "subworld"),
    ("septimont", 8, "overworld"),
    ("fabricatorium", 9, "subworld"),
    ("sanguis", 10, "overworld"),
    ("lahai", 30, "subworld"),
    ("roya", 31, "overworld"),
    ("dimmr", 33, "subworld"),
    ("mengzhou", 35, "overworld"),
    ("simulacrum", 37, "subworld"),
]

# appsample marker category labels (from the site localization: category.*).
CATEGORY_LABELS: dict[str, str] = {
    "featured": "Featured",
    "battle": "Battle",
    "material": "Ascension Material",
    "mineral": "Mineral",
    "monster": "Monster",
    "others": "Others",
}
CATEGORY_ORDER = ("featured", "battle", "material", "mineral", "monster", "others")

# Fallback when a map's own category table does not mention a type (only a few
# markers, e.g. z9 in Vault Underground, fall here).
GLOBAL_FEATURED = {
    "z1", "z2", "z3", "z4", "z6", "z7", "z10", "z11", "z12", "z13", "z14",
    "z17", "z18", "z19", "z20", "z164",
}
GLOBAL_BATTLE = {"z8", "z9", "z251"}
GLOBAL_MATERIAL = {
    "z101", "z102", "z103", "z104", "z105", "z106", "z107", "z108", "z162", "z163",
}
GLOBAL_MINERAL = {"z401", "z402", "z403", "z404", "z405"}


def _icon_name(type_id: str, raw_type: str) -> str:
    """Icon file stem: appsample serves ``markers-v1/<type>.png``.

    ``type`` is the category id (``z9``, ``z401``) used both by the CDN and by
    the marker rows, so the UI can resolve ``icons/<type>.png`` directly.
    """
    return type_id or raw_type


def download_marker_icons(
    out_dir: Path,
    types: set[str],
    *,
    workers: int = 8,
) -> dict[str, int]:
    """Cache one appsample PNG per marker type under ``out_dir/icons``.

    Existing non-empty files are kept, so reruns only fetch new types. A type
    whose download fails is skipped (the UI then draws its category fallback)
    instead of aborting the whole chart build.
    """
    icons_dir = out_dir / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)
    todo = [
        type_id
        for type_id in sorted(types)
        if type_id and not (icons_dir / f"{type_id}.png").is_file()
    ]

    def fetch(type_id: str) -> bool:
        url = f"{MARKER_ICON_BASE}/{type_id}.png"
        try:
            request = urllib.request.Request(url, headers=MARKER_ICON_HEADERS)
            with urllib.request.urlopen(request, timeout=20) as response:
                data = response.read()
        except OSError:
            return False
        if not data.startswith(b"\x89PNG"):
            return False
        (icons_dir / f"{type_id}.png").write_bytes(data)
        return True

    fetched = 0
    if todo:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            fetched = sum(1 for ok in pool.map(fetch, todo) if ok)
    return {
        "types": len(types),
        "cached": len(types) - len(todo),
        "fetched": fetched,
        "failed": len(todo) - fetched,
    }


def _global_group(type_id: str) -> str:
    if type_id in GLOBAL_FEATURED:
        return "Featured"
    if type_id in GLOBAL_BATTLE:
        return "Battle"
    if type_id in GLOBAL_MATERIAL:
        return "Ascension Material"
    if type_id in GLOBAL_MINERAL:
        return "Mineral"
    try:
        number = int(type_id.lstrip("z"))
    except ValueError:
        return "Others"
    if 201 <= number <= 254:
        return "Monster"
    return "Others"


def _group_lookup(mid: int, map_categories: dict[str, Any]) -> dict[str, str]:
    raw = map_categories.get(str(mid), {}).get("category", {})
    lookup: dict[str, str] = {}
    for category in CATEGORY_ORDER:
        values = raw.get(category)
        if not isinstance(values, list):
            continue
        label = CATEGORY_LABELS[category]
        for type_id in values:
            if isinstance(type_id, str):
                lookup.setdefault(type_id, label)
    return lookup


def _chart_pixel(
    lng: float,
    lat: float,
    zoom: int,
    bounds: list[int],
) -> tuple[float, float]:
    """Marker lng/lat -> stitched chart pixel using appsample's convention."""
    ox0, _ox1, _oy0, oy1 = bounds
    scale = 256.0 * (1 << zoom) / 360.0
    return lng * scale - ox0 * 256.0, -lat * scale + (oy1 + 1) * 256.0


def _write_mask(
    chart_path: Path,
    mask_path: Path,
    points: list[tuple[float, float]],
) -> None:
    image = Image.open(chart_path).convert("RGB")
    chart_width, chart_height = image.size
    image.thumbnail((MASK_SIZE, MASK_SIZE), Image.Resampling.BILINEAR)
    width, height = image.size
    rgb = image.load()
    mask = Image.new("L", (width, height), 0)
    out = mask.load()
    for y in range(height):
        for x in range(width):
            r, g, b = rgb[x, y]
            if max(r, g, b) > MASK_THRESHOLD:
                out[x, y] = 255
    # A few markers (e.g. underground Tidal Heritages on Sanguis) sit over
    # black/unrendered chart area; keep them resolvable by dotting their
    # locations into the mask.
    draw = ImageDraw.Draw(mask)
    radius = 2
    for px, py in points:
        mx = int(px / chart_width * width)
        my = int(py / chart_height * height)
        draw.ellipse(
            (mx - radius, my - radius, mx + radius, my + radius),
            fill=255,
        )
    mask_path.parent.mkdir(parents=True, exist_ok=True)
    mask.save(mask_path, format="PNG", optimize=True)


def _calibration_for_frame(
    frame: int,
    calibrations: dict[str, Any] | None,
) -> tuple[float, tuple[float, float]] | None:
    """Scale ratio and HUD offset for a scene from IMAO's calibration samples.

    Returns ``(ratio, offset)`` so the corrected HUD coordinate is
    ``ratio * hud + offset``, or ``None`` when the scene has no calibration.
    The correction is anchored at the centroid of the calibration samples,
    which keeps the measured scale error without inventing an offset.
    """
    if not calibrations:
        return None
    scenes = calibrations.get("scenes")
    if not isinstance(scenes, dict):
        return None
    for entry in scenes.values():
        if not isinstance(entry, dict) or entry.get("state") != frame:
            continue
        transform = entry.get("coordinateTransform")
        samples = entry.get("samples")
        if not isinstance(transform, dict) or not isinstance(samples, list):
            continue
        scale = transform.get("scale")
        if not isinstance(scale, (int, float)) or scale <= 0:
            continue
        ratio = float(scale) / LEGACY_PX_PER_HUD
        if not samples:
            return ratio, (0.0, 0.0)
        mean_x = sum(float(s["game"]["x"]) for s in samples) / len(samples)
        mean_y = sum(float(s["game"]["y"]) for s in samples) / len(samples)
        return ratio, (mean_x * (1.0 - ratio), mean_y * (1.0 - ratio))
    return None


def _apply_calibration(
    hud_to_chart: dict[str, Any],
    frame: int,
    calibrations: dict[str, Any] | None,
) -> dict[str, Any]:
    """Fold the per-scene scale correction into a chart's HUD affine."""
    correction = _calibration_for_frame(frame, calibrations)
    if correction is None:
        return hud_to_chart
    ratio, offset = correction
    matrix = hud_to_chart["A"]
    shift = hud_to_chart["t"]
    ax = float(matrix[0][0]) * ratio
    ay = float(matrix[0][1]) * ratio
    bx = float(matrix[1][0]) * ratio
    by = float(matrix[1][1]) * ratio
    # chart = A * (ratio * hud + offset) + t
    tx = float(matrix[0][0]) * offset[0] + float(matrix[0][1]) * offset[1] + float(shift[0])
    ty = float(matrix[1][0]) * offset[0] + float(matrix[1][1]) * offset[1] + float(shift[1])
    return {"A": [[ax, ay], [bx, by]], "t": [tx, ty]}


def _legacy_frame(reference_region: str) -> int:
    path = LEGACY_MAPS / f"{reference_region}_meta.json"
    if not path.is_file():
        return 8
    try:
        return int(json.loads(path.read_text(encoding="utf-8")).get("frame", 8))
    except (ValueError, OSError):
        return 8


def _approx_tile_count(width: int, height: int) -> int:
    ratio = max(width, height) / 256.0
    max_zoom = max(0, math.ceil(math.log2(ratio))) if ratio > 1 else 0
    total = 0
    for zoom in range(max_zoom + 1):
        factor = 2 ** (max_zoom - zoom)
        lw = max(1, math.ceil(width / factor))
        lh = max(1, math.ceil(height / factor))
        total += math.ceil(lw / 256) * math.ceil(lh / 256)
    return total


def build_chart(
    slug: str,
    mid: int,
    kind: str,
    *,
    alignment: dict[str, Any],
    markers: list[dict[str, Any]],
    labels: dict[str, str],
    map_categories: dict[str, Any],
    calibrations: dict[str, Any] | None,
    out_dir: Path,
    cache_maps_dir: Path,
    skip_tiles: bool,
    tile_format: str = TILE_FORMAT,
) -> dict[str, Any]:
    chart_meta = json.loads((CHARTS / f"{slug}_meta.json").read_text(encoding="utf-8"))
    width = int(chart_meta["width"])
    height = int(chart_meta["height"])
    label = labels.get(str(mid)) or chart_meta.get("label") or slug
    reference_region = str(alignment.get("reference_region") or "")
    frame = _legacy_frame(reference_region)
    hud_to_chart = _apply_calibration(
        alignment["hud_to_chart"], frame, calibrations
    )

    # --- markers -----------------------------------------------------------
    group_lookup = _group_lookup(mid, map_categories)
    marker_rows: list[dict[str, Any]] = []
    for row in markers:
        if int(row["mid"]) != mid:
            continue
        x, y = _chart_pixel(
            float(row["lng"]), float(row["lat"]), int(chart_meta["zoom"]),
            list(chart_meta["tile_bounds"]),
        )
        type_id = str(row["type"])
        raw_type = str(row.get("rawType") or type_id)
        group = group_lookup.get(type_id) or _global_group(type_id)
        desc = str(row.get("desc") or "").strip()
        marker_rows.append(
            {
                "id": f"{mid}:{row['id']}",
                "name": str(row.get("name") or type_id),
                "category": group,
                "group": group,
                "type": type_id,
                "x": round(x, 2),
                "y": round(y, 2),
                "description": desc or None,
                "icon": f"icons/{_icon_name(type_id, raw_type)}.png",
            }
        )
    markers_out = out_dir / "markers" / f"{slug}.json"
    markers_out.parent.mkdir(parents=True, exist_ok=True)
    markers_out.write_text(
        json.dumps(marker_rows, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # --- tile pyramid ------------------------------------------------------
    tile_dir = out_dir / "tiles" / slug
    if skip_tiles:
        ratio = max(width, height) / 256.0
        max_zoom = max(0, math.ceil(math.log2(ratio))) if ratio > 1 else 0
        tile_count = _approx_tile_count(width, height)
        elapsed = 0.0
    else:
        if tile_dir.exists():
            shutil.rmtree(tile_dir)
        started = time.perf_counter()
        pyramid = build_tile_pyramid(
            CHARTS / f"{slug}.png",
            tile_dir,
            tile_size=256,
            manifest_path=tile_dir / "tiles.json",
            image_format=tile_format,
        )
        max_zoom = pyramid.max_zoom
        tile_count = pyramid.tile_count
        elapsed = time.perf_counter() - started

    # --- tracker manifest + content mask ----------------------------------
    mask_name = f"{slug}_mask.png"
    mask_path = cache_maps_dir / mask_name
    _write_mask(
        CHARTS / f"{slug}.png",
        mask_path,
        [(float(row["x"]), float(row["y"])) for row in marker_rows],
    )
    app_meta = {
        "region": slug,
        "label": label,
        "kind": kind,
        "frame": frame,
        "width": width,
        "height": height,
        "zoom": int(chart_meta["zoom"]),
        "tile_bounds": chart_meta["tile_bounds"],
        "hud_to_chart": hud_to_chart,
        "mask": mask_name,
    }
    (cache_maps_dir / f"{slug}_meta.json").write_text(
        json.dumps(app_meta, indent=2),
        encoding="utf-8",
    )

    print(
        f"  {slug:13} {label:<30} {width}x{height} "
        f"z0-{max_zoom} {tile_count} tiles, {len(marker_rows)} markers "
        f"({elapsed:.1f}s)",
        flush=True,
    )
    return {
        "region": slug,
        "label": label,
        "group": "Atlas",
        "kind": kind,
        "frame": app_meta["frame"],
        "width": width,
        "height": height,
        "maxZoom": max_zoom,
        "minZoom": 0,
        "tileCount": tile_count,
        "tilesPath": f"/tiles/{slug}/{{z}}/{{x}}/{{y}}.{tile_format}",
        "markersPath": f"/markers/{slug}.json",
        "markerCount": len(marker_rows),
        "members": [{"region": slug, "offsetX": 0, "offsetY": 0}],
        "hudToChart": hud_to_chart,
    }


def _prune(out_dir: Path, cache_maps_dir: Path, keep: set[str]) -> None:
    tiles_root = out_dir / "tiles"
    if tiles_root.is_dir():
        for entry in tiles_root.iterdir():
            if entry.is_dir() and entry.name not in keep:
                shutil.rmtree(entry, ignore_errors=True)
    markers_root = out_dir / "markers"
    if markers_root.is_dir():
        for entry in markers_root.glob("*.json"):
            if entry.stem not in keep:
                entry.unlink()
    if cache_maps_dir.is_dir():
        for entry in cache_maps_dir.iterdir():
            stale_meta = (
                entry.name.endswith("_meta.json")
                and entry.stem.replace("_meta", "") not in keep
            )
            stale_mask = (
                entry.name.endswith("_mask.png")
                and entry.name[: -len("_mask.png")] not in keep
            )
            if stale_meta or stale_mask:
                entry.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "web" / "public")
    parser.add_argument(
        "--regions",
        default="",
        help="Comma-separated chart slugs to build (default with --all)",
    )
    parser.add_argument("--all", action="store_true", help="Build every chart")
    parser.add_argument(
        "--skip-tiles",
        action="store_true",
        help="Refresh markers, catalog and tracker metas without rebuilding tiles",
    )
    parser.add_argument(
        "--tile-format",
        choices=sorted(TILE_FORMATS),
        default=TILE_FORMAT,
        help=f"Tile image format (default: {TILE_FORMAT})",
    )
    args = parser.parse_args(argv)

    alignments = json.loads(ALIGNMENTS.read_text(encoding="utf-8"))
    payload = json.loads(MARKERS_SOURCE.read_text(encoding="utf-8"))
    markers = payload["markers"]
    labels = json.loads(REGION_NAMES.read_text(encoding="utf-8"))
    map_categories = json.loads(MAP_CATEGORIES.read_text(encoding="utf-8"))
    calibrations: dict[str, Any] | None = None
    if CALIBRATIONS.is_file():
        try:
            calibrations = json.loads(CALIBRATIONS.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            calibrations = None

    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_maps_dir = CACHE / "maps"
    cache_maps_dir.mkdir(parents=True, exist_ok=True)

    catalog_by_slug = {
        slug: (slug, mid, kind) for slug, mid, kind in CATALOG
    }
    if args.all:
        requested = [slug for slug, _mid, _kind in CATALOG]
    else:
        requested = [part.strip() for part in args.regions.split(",") if part.strip()]
        if not requested:
            raise SystemExit(
                "no maps: pass --all or --regions main,lahai "
                f"(available: {', '.join(catalog_by_slug)})"
            )
        unknown = [slug for slug in requested if slug not in catalog_by_slug]
        if unknown:
            raise SystemExit(
                f"unknown map(s) {', '.join(unknown)}. "
                f"Available: {', '.join(catalog_by_slug)}"
            )

    built: dict[str, dict[str, Any]] = {}
    for slug in requested:
        _slug, mid, kind = catalog_by_slug[slug]
        alignment = alignments.get(slug)
        if not alignment:
            raise SystemExit(f"missing alignment for chart '{slug}'")
        built[slug] = build_chart(
            slug,
            mid,
            kind,
            alignment=alignment,
            markers=markers,
            labels=labels,
            map_categories=map_categories,
            calibrations=calibrations,
            out_dir=out_dir,
            cache_maps_dir=cache_maps_dir,
            skip_tiles=args.skip_tiles,
            tile_format=args.tile_format,
        )

    all_types: set[str] = set()
    for _slug, mid, _kind in CATALOG:
        all_types.update(
            str(row["type"]) for row in markers if int(row["mid"]) == mid
        )
    icon_report = download_marker_icons(out_dir, all_types)
    print(
        "marker icons: "
        f"{icon_report['types']} types, {icon_report['cached']} cached, "
        f"{icon_report['fetched']} downloaded, {icon_report['failed']} failed "
        f"-> {out_dir / 'icons'}",
        flush=True,
    )

    index_path = out_dir / "regions.json"
    if args.all:
        ordered = [built[slug] for slug, _mid, _kind in CATALOG]
        _prune(
            out_dir,
            cache_maps_dir,
            {slug for slug, _mid, _kind in CATALOG},
        )
    else:
        existing: dict[str, dict[str, Any]] = {}
        if index_path.is_file():
            try:
                for item in json.loads(index_path.read_text(encoding="utf-8")).get(
                    "regions", []
                ):
                    existing[item["region"]] = item
            except (ValueError, OSError):
                existing = {}
        existing.update(built)
        order = {slug: i for i, (slug, _m, _k) in enumerate(CATALOG)}
        ordered = sorted(
            existing.values(),
            key=lambda item: (order.get(item["region"], len(order)), item["region"]),
        )
    index_path.write_text(
        json.dumps({"regions": ordered}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"wrote {index_path.relative_to(ROOT)} ({len(ordered)} maps)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
