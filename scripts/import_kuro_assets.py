#!/usr/bin/env python3
"""Import Wuthering Waves map tiles & markers for local use (git-ignored).

Downloads region metadata, official Kuro map tiles, community-curated marker
datasets (from kahvia-d/IMAO & Kuro public static CDN), and marker icons into
``assets/``, and stitches full-region reference maps for the alignment and
tracker scripts.

The web map catalog is built separately by ``scripts/build_web_regions.py``
from the appsample charts.

Examples:
    python scripts/import_kuro_assets.py --list
    python scripts/import_kuro_assets.py --region jinzhou
    python scripts/import_kuro_assets.py --region all --workers 12
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.coordinates import game_to_pixel  # noqa: E402
from tracker.marker_catalog import TypeInfo, build_type_info, icon_ids  # noqa: E402

IMAO_RAW_BASE = "https://raw.githubusercontent.com/kahvia-d/IMAO/main"
WW_DATA_RAW_BASE = "https://raw.githubusercontent.com/Arikatsu/WutheringWaves_Data/3.8"
KURO_TILE_BASE = "https://web-static.kurobbs.com/mcmap/tiles"

TILE_SIZE = 1024
VIRTUAL_MAP_SIZE = 850.0
IMAGERY_MIN_BYTES = 100_000  # Transparent placeholder tiles are ~22-56 KB
OCEAN_RGB = (4, 38, 52)

# Common Kuro map marker terms (Chinese -> English)
BUILTIN_ZH_TO_EN: dict[str, str] = {
    "中枢信标": "Resonance Nexus",
    "小型信标": "Resonance Beacon",
    "奇藏箱": "Supply Chest",
    "物资箱": "Supply Chest",
    "潮汐之遗": "Tidal Heritage",
    "声匣": "Sonance Casket",
    "定风铎": "Windchimer",
    "飞猎手": "Bobfly",
    "观景点": "Viewpoint",
    "无音区": "Tacet Field",
    "先行公约": "Pioneer Association",
    "纪念品商店": "Souvenir Store",
    "“纪念品”商店": "Souvenir Store",
    "声骸": "Echo",
    "全息战略": "Tactical Hologram",
    "隙声蝶": "Sonance Butterfly",
    "寻音元件": "Sonance Element",
    "流萤": "Firefly",
    "碎星": "Starshard",
    "溢彩画": "Overflowing Palette",
    "梦境巡游": "Dream Patrol",
}

# Fallback scene origins from IMao-Core/src/Coordinate/CoordinateStruct.h
DEFAULT_SCENE_ORIGINS: dict[int, tuple[float, float]] = {
    8: (2474.0, 1957.0),
    900: (8593.0, 1382.0),
    905: (7437.0, 13783.0),
    903: (2433.0, 9030.0),
    906: (21662.0, 13138.0),
    902: (0.0, 0.0),
    909: (0.0, 0.0),
    910: (0.0, 0.0),
    912: (0.0, 0.0),
}

# Coarse category mapping for web/src/lib/mapCoords.ts colors
CATEGORY_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("Waypoint", ("信标", "中枢", "beacon", "nexus", "waypoint", "传送", "界碑")),
    ("Chest", ("宝箱", "物资箱", "奇藏", "潮汐之遗", "chest", "supply", "casket", "声匣", "飞猎手")),
    ("Echo", ("声骸", "红名", "boss", "残像", "echo", "梦魇", "角斗", "巨浪")),
    ("Puzzle", ("解谜", "机关", "挑战", "puzzle", "challenge", "寻音", "隙声")),
    ("Quest", ("任务", "危行", "纪闻", "quest", "见闻")),
    ("Resource", ("采集", "矿物", "植物", "矿", "花", "草", "果", "fish", "ore", "plant", "resource")),
]


_RETRYABLE_HTTP = (429, 500, 502, 503, 504)


def fetch_bytes(url: str, timeout: int = 30, attempts: int = 3) -> bytes:
    """Download ``url``, retrying transient proxy/CDN errors with backoff."""
    last_error: Exception | None = None
    for attempt in range(max(1, attempts)):
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "wuwa-live-map-importer/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in _RETRYABLE_HTTP:
                raise
            last_error = exc
        except OSError as exc:
            last_error = exc
        if attempt + 1 < attempts:
            time.sleep(0.5 * (attempt + 1))
    assert last_error is not None
    raise last_error


def fetch_cached_json(url: str, cache_path: Path, refresh: bool = False) -> Any:
    if cache_path.exists() and not refresh:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    raw = fetch_bytes(url)
    cache_path.write_bytes(raw)
    return json.loads(raw.decode("utf-8"))


def classify_category(type_name: str, description: str) -> str:
    haystack = f"{type_name} {description}".lower()
    for category, keywords in CATEGORY_KEYWORDS:
        if any(kw in haystack for kw in keywords):
            return category
    return "Other"


def build_filter_lookup(filter_items: dict[str, Any]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for group in filter_items.values():
        if not isinstance(group, dict):
            continue
        for key, val in group.items():
            if not isinstance(val, dict):
                continue
            en = str(val.get("en-US") or "").strip()
            zh = str(val.get("zh-CN") or "").strip()
            # Some entries have numeric placeholder in en-US
            if en and en != key and not en.isdigit():
                lookup[key] = en
            elif zh:
                lookup[key] = zh
    return lookup


def build_zh_to_en_map(cache_dir: Path, refresh: bool = False) -> dict[str, str]:
    """Build a Chinese -> English lookup table from WutheringWaves_Data textmaps."""
    mapping = dict(BUILTIN_ZH_TO_EN)
    pairs = [
        ("Textmaps/zh-Hans/item/ItemInfo.json", "Textmaps/en/item/ItemInfo.json", "item_info"),
        ("Textmaps/zh-Hans/area/Area.json", "Textmaps/en/area/Area.json", "area"),
    ]
    for zh_rel, en_rel, tag in pairs:
        try:
            zh_rows = fetch_cached_json(
                f"{WW_DATA_RAW_BASE}/{zh_rel}",
                cache_dir / f"textmaps/{tag}_zh.json",
                refresh=refresh,
            )
            en_rows = fetch_cached_json(
                f"{WW_DATA_RAW_BASE}/{en_rel}",
                cache_dir / f"textmaps/{tag}_en.json",
                refresh=refresh,
            )
        except Exception:  # noqa: BLE001
            continue
        zh_by_id = {row["Id"]: str(row.get("Content") or "").strip() for row in zh_rows if "Id" in row}
        for row in en_rows:
            rid = row.get("Id")
            en_text = str(row.get("Content") or "").strip()
            zh_text = zh_by_id.get(rid, "")
            if zh_text and en_text and zh_text not in mapping and len(zh_text) <= 40:
                mapping[zh_text] = en_text
    return mapping


def translate_marker_name(
    raw_name: str,
    filter_name: str,
    zh_to_en: dict[str, str],
) -> str:
    for candidate in (filter_name, raw_name):
        if candidate in zh_to_en:
            return zh_to_en[candidate]
    # Substring fallback for compound Chinese names (e.g. "七丘声匣回收" -> contains "声匣")
    for zh_key, en_val in BUILTIN_ZH_TO_EN.items():
        if zh_key in raw_name:
            return en_val
    return filter_name or raw_name


def has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def load_scene_origins(calibrations: dict[str, Any]) -> dict[int, tuple[float, float]]:
    origins = dict(DEFAULT_SCENE_ORIGINS)
    scenes = calibrations.get("scenes", {})
    if isinstance(scenes, dict):
        for entry in scenes.values():
            if not isinstance(entry, dict) or not entry.get("passed"):
                continue
            state = entry.get("state")
            tf = entry.get("coordinateTransform") or {}
            if isinstance(state, int) and "originX" in tf and "originY" in tf:
                origins[state] = (float(tf["originX"]), float(tf["originY"]))
    return origins


def download_tile(
    url: str,
    dest: Path,
    min_bytes: int = IMAGERY_MIN_BYTES,
) -> tuple[Path, str]:
    if dest.exists():
        size = dest.stat().st_size
        return dest, "cached" if size >= min_bytes else "placeholder"
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = fetch_bytes(url, timeout=45)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return dest, "missing"
        return dest, f"http_{exc.code}"
    except Exception as exc:  # noqa: BLE001
        return dest, f"err:{exc}"

    if len(data) < min_bytes:
        # Write 0-byte marker or small placeholder so we don't re-fetch every run
        dest.write_bytes(b"")
        return dest, "placeholder"
    dest.write_bytes(data)
    return dest, "downloaded"


def stitch_region(
    region: dict[str, Any],
    resource_version: str,
    tiles_dir: Path,
    out_image: Path,
    workers: int = 8,
) -> dict[str, Any]:
    bounds = region.get("tileBounds") or region.get("untrustedPointWindow")
    if not bounds:
        raise RuntimeError(f"Region {region['id']} has no tileBounds.")

    state = int(region["frame"])
    min_x, max_x = int(bounds["minX"]), int(bounds["maxX"])
    min_y, max_y = int(bounds["minY"]), int(bounds["maxY"])

    tasks: list[tuple[int, int, str, Path]] = []
    for tx in range(min_x, max_x + 1):
        for ty in range(min_y, max_y + 1):
            fname = f"{state}_{tx}_{ty}.png"
            url = f"{KURO_TILE_BASE}/{resource_version}/{state}/{fname}"
            dest = tiles_dir / str(state) / fname
            tasks.append((tx, ty, url, dest))

    stats = {"downloaded": 0, "cached": 0, "placeholder": 0, "missing": 0, "error": 0}
    valid_tiles: list[tuple[int, int, Path]] = []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(download_tile, url, dest): (tx, ty, dest)
            for tx, ty, url, dest in tasks
        }
        for fut in as_completed(futures):
            tx, ty, dest = futures[fut]
            _, status = fut.result()
            if status in stats:
                stats[status] += 1
            else:
                stats["error"] += 1
            if status in ("downloaded", "cached"):
                valid_tiles.append((tx, ty, dest))

    grid_w = max_x - min_x + 1
    grid_h = max_y - min_y + 1
    canvas_w = grid_w * TILE_SIZE
    canvas_h = grid_h * TILE_SIZE

    canvas = Image.new("RGBA", (canvas_w, canvas_h), (*OCEAN_RGB, 255))
    for tx, ty, path in valid_tiles:
        px = (tx - min_x) * TILE_SIZE
        # Kuro tileY increases northward (+ty = North, -ty = South)
        py = (max_y - ty) * TILE_SIZE
        with Image.open(path) as tile_img:
            arr = np.array(tile_img.convert("RGBA"))
            # Replace pure-black edge padding in Kuro ocean tiles with ocean color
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
            canvas.paste(tile_rgba, (px, py), tile_rgba)

    out_image.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_image, format="PNG")
    return {
        "width": canvas_w,
        "height": canvas_h,
        "minX": min_x,
        "maxX": max_x,
        "minY": min_y,
        "maxY": max_y,
        "validTiles": len(valid_tiles),
        "stats": stats,
    }


def export_region_markers(
    region: dict[str, Any],
    state_items: list[dict[str, Any]],
    origins: dict[int, tuple[float, float]],
    filter_lookup: dict[str, str],
    zh_to_en: dict[str, str],
    stitch_meta: dict[str, Any],
    out_markers: Path,
    type_info: dict[str, TypeInfo] | None = None,
) -> int:
    state = int(region["frame"])
    origin_x, origin_y = origins.get(state, (0.0, 0.0))
    min_x = int(stitch_meta["minX"])
    max_y = int(stitch_meta["maxY"])
    width = int(stitch_meta["width"])
    height = int(stitch_meta["height"])
    country_id = region.get("countryId")

    exported: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for item_group in state_items:
        type_id = str(item_group.get("id") or "")
        raw_name = str(item_group.get("name") or type_id)
        filter_name = filter_lookup.get(type_id) or filter_lookup.get(raw_name) or raw_name
        display_name = translate_marker_name(raw_name, filter_name, zh_to_en)
        locs = item_group.get("location") or []
        for loc in locs:
            if state == 8 and country_id is not None and loc.get("countryId") != country_id:
                continue
            raw_x = loc.get("x")
            raw_y = loc.get("y")
            if raw_x is None or raw_y is None:
                continue

            game_x = (float(raw_x) - origin_x) / 100.0
            game_y = (float(raw_y) - origin_y) / 100.0
            # Same projection the live tracker uses (tracker/coordinates.py).
            px_x, px_y = game_to_pixel(game_x, game_y, min_x, max_y)

            if not (0 <= px_x <= width and 0 <= px_y <= height):
                continue

            mid = str(loc.get("id") or f"{type_id}-{len(exported)}")
            if mid in seen_ids:
                continue
            seen_ids.add(mid)

            raw_desc = str(loc.get("description") or "").strip()
            category = classify_category(f"{raw_name} {display_name}", raw_desc)
            desc = (
                f"{region['id'].title()} · {category}"
                if not raw_desc or has_cjk(raw_desc)
                else raw_desc
            )
            info = type_info.get(type_id) if type_info else None
            mark = {
                "id": mid,
                "name": info.label if info and info.label else display_name,
                "category": category,
                "x": round(px_x, 2),
                "y": round(px_y, 2),
                "description": desc,
            }
            if info is not None:
                mark["type"] = type_id
                mark["group"] = info.group
                if info.icon:
                    mark["icon"] = info.icon
            exported.append(mark)

    out_markers.parent.mkdir(parents=True, exist_ok=True)
    out_markers.write_text(
        json.dumps(exported, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return len(exported)


def download_marker_icons(
    icons_dir: Path,
    *,
    manifest: dict[str, Any],
    workers: int = 8,
    refresh: bool = False,
) -> dict[str, int]:
    """Download per-type marker icons listed in IMAO's ``icon-manifest.json``.

    The manifest maps a marker type id (``310000620``) to a repo-relative path
    (``icons/icon-0000.png``); each icon is a small PNG served from the same
    raw GitHub tree as the other IMAO metadata. Existing files are kept unless
    ``refresh`` is set, so reruns only fetch what is missing.
    """
    icons_dir.mkdir(parents=True, exist_ok=True)
    entries = manifest.get("icons") if isinstance(manifest, dict) else None
    if not isinstance(entries, dict):
        print("warning: icon-manifest.json has no 'icons' table; skipping icons")
        return {"written": 0, "skipped": 0, "failed": 0}
    jobs: list[tuple[str, str, Path]] = []
    skipped = 0
    for type_id, relative in entries.items():
        if not isinstance(type_id, str) or not isinstance(relative, str):
            continue
        dest = icons_dir / f"{type_id}.png"
        if dest.is_file() and dest.stat().st_size > 0 and not refresh:
            skipped += 1
            continue
        jobs.append((type_id, relative, dest))
    if not jobs:
        return {"written": 0, "skipped": skipped, "failed": 0}

    def fetch_one(job: tuple[str, str, Path]) -> bool:
        _type_id, relative, dest = job
        url = f"{IMAO_RAW_BASE}/Assets/KuroMap/{relative}"
        try:
            data = fetch_bytes(url)
        except Exception:  # noqa: BLE001 - a missing icon is not fatal
            return False
        if not data.startswith(b"\x89PNG"):
            return False
        dest.write_bytes(data)
        return True

    failed = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for ok in pool.map(fetch_one, jobs):
            if not ok:
                failed += 1
    written = len(jobs) - failed
    print(f"marker icons: {written} downloaded, {skipped} cached, {failed} failed -> {icons_dir}")
    return {"written": written, "skipped": skipped, "failed": failed}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Import Wuthering Waves maps and markers into local assets/.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--list", action="store_true", help="List available regions and exit")
    parser.add_argument(
        "--region",
        default=None,
        help="Comma-separated region IDs (e.g. jinzhou,blackshores) or 'all'",
    )
    parser.add_argument("--workers", type=int, default=8, help="Concurrent tile downloads")
    parser.add_argument("--refresh-meta", action="store_true", help="Re-download cached JSONs")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cache_dir = ROOT / "assets/kuro_cache"
    maps_dir = ROOT / "assets/maps"

    print("Loading Kuro/IMAO metadata...")
    regions_data = fetch_cached_json(
        f"{IMAO_RAW_BASE}/map-regions/regions.json",
        cache_dir / "regions.json",
        refresh=args.refresh_meta,
    )
    manifest_data = fetch_cached_json(
        f"{IMAO_RAW_BASE}/Assets/KuroMap/manifest.json",
        cache_dir / "manifest.json",
        refresh=args.refresh_meta,
    )
    calibrations_data = fetch_cached_json(
        f"{IMAO_RAW_BASE}/Assets/KuroMap/scene-calibrations.json",
        cache_dir / "scene-calibrations.json",
        refresh=args.refresh_meta,
    )
    filter_items_data = fetch_cached_json(
        f"{IMAO_RAW_BASE}/Assets/KuroMap/filter-items.json",
        cache_dir / "filter-items.json",
        refresh=args.refresh_meta,
    )

    regions: list[dict[str, Any]] = regions_data["regions"]
    # Add unified Overworld virtual region (all frame=8 maps combined seamlessly)
    f8_tiles = [
        p for p in (cache_dir / "tiles/8").glob("8_*.png") if p.stat().st_size >= IMAGERY_MIN_BYTES
    ] if (cache_dir / "tiles/8").exists() else []
    if f8_tiles:
        f8_coords = [tuple(int(v) for v in p.stem.split("_")[1:]) for p in f8_tiles]
        regions.append(
            {
                "id": "overworld",
                "name": "Solaris-3 Overworld",
                "frame": 8,
                "countryId": None,
                "tileBounds": {
                    "minX": min(c[0] for c in f8_coords),
                    "maxX": max(c[0] for c in f8_coords),
                    "minY": min(c[1] for c in f8_coords),
                    "maxY": max(c[1] for c in f8_coords),
                },
            }
        )
    by_id = {r["id"]: r for r in regions}
    resource_version = str(
        regions_data.get("generatedFrom", {}).get("kuroResourceVersion")
        or manifest_data.get("resourceVersion")
    )
    origins = load_scene_origins(calibrations_data)
    filter_lookup = build_filter_lookup(filter_items_data)
    zh_to_en = build_zh_to_en_map(cache_dir, refresh=args.refresh_meta)
    marker_icons_dir = ROOT / "assets" / "marker_icons"
    icon_manifest = fetch_cached_json(
        f"{IMAO_RAW_BASE}/Assets/KuroMap/icon-manifest.json",
        cache_dir / "icon-manifest.json",
        refresh=args.refresh_meta,
    )
    download_marker_icons(
        marker_icons_dir,
        manifest=icon_manifest,
        workers=args.workers,
        refresh=args.refresh_meta,
    )
    type_info = build_type_info(
        filter_items_data,
        zh_to_en,
        icon_ids(marker_icons_dir),
    )

    if args.list or not args.region:
        print(f"\nAvailable regions (resourceVersion={resource_version}):")
        for r in regions:
            tb = r.get("tileBounds") or {}
            cells = (
                (int(tb["maxX"]) - int(tb["minX"]) + 1)
                * (int(tb["maxY"]) - int(tb["minY"]) + 1)
                if tb
                else 0
            )
            print(
                f"  {r['id']:<16} frame={r['frame']:<4} "
                f"country={r.get('countryId')}  tiles={cells:<4} ({r['name']})"
            )
        return 0

    if args.region == "all":
        selected = [r["id"] for r in regions]
    else:
        selected = [s.strip() for s in args.region.split(",") if s.strip()]
        for rid in selected:
            if rid not in by_id:
                print(f"Unknown region '{rid}'. Run --list to see valid IDs.", file=sys.stderr)
                return 2

    state_cache: dict[int, list[dict[str, Any]]] = {}
    for rid in selected:
        region = by_id[rid]
        state = int(region["frame"])
        print(f"\n=== Importing region '{rid}' (frame={state}) ===")

        out_img = maps_dir / f"{rid}.png"
        stitch_meta = stitch_region(
            region=region,
            resource_version=resource_version,
            tiles_dir=cache_dir / "tiles",
            out_image=out_img,
            workers=args.workers,
        )
        print(
            f"Stitched {out_img.name}: {stitch_meta['width']}x{stitch_meta['height']} "
            f"({stitch_meta['validTiles']} valid tiles, stats={stitch_meta['stats']})"
        )

        if state not in state_cache:
            state_cache[state] = fetch_cached_json(
                f"{IMAO_RAW_BASE}/Assets/KuroMap/states/state-{state}.json",
                cache_dir / f"state-{state}.json",
                refresh=args.refresh_meta,
            )

        out_markers = maps_dir / f"{rid}_markers.json"
        count = export_region_markers(
            region=region,
            state_items=state_cache[state],
            origins=origins,
            filter_lookup=filter_lookup,
            zh_to_en=zh_to_en,
            stitch_meta=stitch_meta,
            out_markers=out_markers,
            type_info=type_info,
        )
        print(f"Exported {count} markers -> {out_markers}")

        meta_path = maps_dir / f"{rid}_meta.json"
        meta_path.write_text(
            json.dumps(
                {
                    "region": rid,
                    "frame": state,
                    "resourceVersion": resource_version,
                    "markerCount": count,
                    **stitch_meta,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
