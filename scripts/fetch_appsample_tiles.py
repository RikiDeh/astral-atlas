"""Download appsample tile mosaics for every map into the git-ignored cache.

Uses the appsample Leaflet tile convention (EPSG:3857 centered at 0,0):

    S  = 256 * 2^z / 360
    tx = floor(lng * 2^z / 360)
    ty = ceil(lat * 2^z / 360) - 1
    local pixel = (lng * S, -lat * S)
    tile (tx, ty) covers local px [tx*256, (tx+1)*256) x [-(ty+1)*256, -ty*256)

Outputs (assets/appsample_cache):
  tiles/<mid>/<z>/<tx>_<ty>.jpg   downloaded tiles
  charts/<slug>.png               stitched max-zoom mosaic (chart pixels)
  charts/<slug>_meta.json         tile range, zoom, size, transform inputs
"""

from __future__ import annotations

import io
import json
import math
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "assets" / "appsample_cache"
TILES = CACHE / "tiles"
CHARTS = CACHE / "charts"

DEFAULT_BOUNDS = {
    10: (-2, 1, -2, 1),
    11: (-4, 3, -4, 3),
    12: (-8, 7, -8, 7),
    13: (-16, 15, -16, 15),
    14: (-32, 31, -32, 31),
    15: (-64, 63, -64, 63),
}

SLUGS = {
    1: "main",
    2: "tethys",
    3: "rinascita",
    4: "riccioli",
    5: "vault",
    6: "beohr",
    7: "avinoleum",
    8: "septimont",
    9: "fabricatorium",
    10: "sanguis",
    30: "lahai",
    31: "roya",
    33: "dimmr",
    35: "mengzhou",
    37: "simulacrum",
}

MARGIN_TILES = 2


def tile_xy(lng: float, lat: float, z: int) -> tuple[int, int]:
    return math.floor(lng * (1 << z) / 360.0), math.ceil(lat * (1 << z) / 360.0) - 1


def local_origin(x0: int, y1: int) -> tuple[float, float]:
    """Top-left corner of the mosaic in appsample local pixels."""
    return x0 * 256.0, -(y1 + 1) * 256.0


def fetch_tile(url: str, dest: Path, attempts: int = 3) -> bytes | None:
    if dest.exists():
        return dest.read_bytes()
    for attempt in range(max(1, attempts)):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            data = urllib.request.urlopen(req, timeout=25).read()
            dest.write_bytes(data)
            return data
        except Exception:  # noqa: BLE001 - transient CDN errors are retried
            if attempt + 1 < attempts:
                time.sleep(0.5 * (attempt + 1))
    # Do not cache the failure: a later run should retry the tile.
    return None


def classify(data: bytes | None) -> str:
    if not data:
        return "missing"
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        arr = np.array(im)
    except Exception:
        return "bad"
    if arr.max() <= 10:
        return "black"
    if float(arr.std()) < 1.5:
        return "flat"
    return "ok"


def read_tile(path: Path) -> Image.Image | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    try:
        im = Image.open(path).convert("RGB")
        if im.size != (256, 256):
            im = im.resize((256, 256))
        return im
    except Exception:
        return None


def main() -> None:
    payload = json.loads((CACHE / "markers.json").read_text())
    maps = payload["maps"]
    markers = payload["markers"]
    per_map: dict[int, list[tuple[float, float]]] = {}
    for marker in markers:
        per_map.setdefault(marker["mid"], []).append((marker["lng"], marker["lat"]))

    report: dict[str, object] = {}
    for mid_key in sorted(per_map, key=int):
        mid = int(mid_key)
        slug = SLUGS.get(mid)
        if slug is None:
            # Upstream adds new maps before this project ships chart support.
            # Skip them instead of failing the whole CI asset refresh.
            print(f"mid {mid:2} unsupported; skipping (no chart catalog entry)", flush=True)
            continue
        cfg = maps[str(mid)]
        z = int(cfg["maxZoom"])
        bounds = (cfg.get("tileBounds") or {}).get(str(z))
        if bounds:
            tb = (bounds["minX"], bounds["maxX"], bounds["minY"], bounds["maxY"])
        else:
            tb = DEFAULT_BOUNDS[z]
        pts = [tile_xy(lng, lat, z) for lng, lat in per_map[mid]]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0 = max(tb[0], min(xs) - MARGIN_TILES)
        x1 = min(tb[1], max(xs) + MARGIN_TILES)
        y0 = max(tb[2], min(ys) - MARGIN_TILES)
        y1 = min(tb[3], max(ys) + MARGIN_TILES)

        tile_dir = TILES / str(mid) / str(z)
        tile_dir.mkdir(parents=True, exist_ok=True)

        # Grow the rectangle until a full ring around the imagery bbox is
        # empty (outside tileBounds, black, flat or 404). Some maps have land
        # that reaches well past the outermost marker.
        seen: dict[tuple[int, int], str] = {}
        attempts = 0
        while True:
            attempts += 1
            coords = [
                (x, y)
                for x in range(x0, x1 + 1)
                for y in range(y0, y1 + 1)
                if (x, y) not in seen
            ]
            if coords:
                urls = [
                    (cfg["url"].format(z=z, x=x, y=y), tile_dir / f"{x}_{y}.jpg")
                    for x, y in coords
                ]
                with ThreadPoolExecutor(max_workers=24) as pool:
                    datas = list(pool.map(lambda item: fetch_tile(*item), urls))
                for xy, data in zip(coords, datas, strict=False):
                    seen[xy] = classify(data)
            ok_coords = [xy for xy, kind in seen.items() if kind == "ok"]
            if not ok_coords:
                raise SystemExit(f"mid {mid} has no ok tiles")
            nx0 = max(tb[0], min(c[0] for c in ok_coords) - 1)
            nx1 = min(tb[1], max(c[0] for c in ok_coords) + 1)
            ny0 = max(tb[2], min(c[1] for c in ok_coords) - 1)
            ny1 = min(tb[3], max(c[1] for c in ok_coords) + 1)
            if (nx0, nx1, ny0, ny1) == (x0, x1, y0, y1):
                break
            x0, x1, y0, y1 = nx0, nx1, ny0, ny1
            if attempts > 40:
                raise SystemExit(f"mid {mid} tile expansion did not converge")

        ox0, ox1, oy0, oy1 = x0, x1, y0, y1
        counts: dict[str, int] = {}
        for x in range(ox0, ox1 + 1):
            for y in range(oy0, oy1 + 1):
                kind = seen.get((x, y), "missing")
                counts[kind] = counts.get(kind, 0) + 1
        total_tiles = len(seen)

        width = (ox1 - ox0 + 1) * 256
        height = (oy1 - oy0 + 1) * 256
        canvas = Image.new("RGB", (width, height), (0, 0, 0))
        for x in range(ox0, ox1 + 1):
            for y in range(oy0, oy1 + 1):
                im = read_tile(tile_dir / f"{x}_{y}.jpg")
                if im is None:
                    continue
                px = (x - ox0) * 256
                py = (oy1 - y) * 256
                canvas.paste(im, (px, py))

        CHARTS.mkdir(parents=True, exist_ok=True)
        chart_path = CHARTS / f"{slug}.png"
        canvas.save(chart_path, optimize=False)
        meta = {
            "mid": mid,
            "slug": slug,
            "label": {
                1: "Main Map",
                2: "Tethys",
                3: "Rinascita",
                4: "Riccioli Islands",
                5: "Vault Underground",
                6: "Beohr Waters",
                7: "Avinoleum",
                8: "Septimont",
                9: "Fabricatorium of the Deep",
                10: "Sanguis Plateaus",
                30: "Lahai-Roi",
                31: "Roya Frostlands",
                33: "Dimmr Plains",
                35: "Mengzhou: Land of Xuanfang",
                37: "Simulacrum Nexus of Mengzhou",
            }[mid],
            "zoom": z,
            "tile_bounds": [ox0, ox1, oy0, oy1],
            "width": width,
            "height": height,
        }
        (CHARTS / f"{slug}_meta.json").write_text(json.dumps(meta, indent=1))
        report[str(mid)] = {
            "slug": slug,
            "zoom": z,
            "bounds": meta["tile_bounds"],
            "size": [width, height],
            "counts": counts,
        }
        print(
            f"mid {mid:2} {slug:12} z{z} tiles {total_tiles:4} {counts} "
            f"chart {width}x{height} at {meta['tile_bounds']}",
            flush=True,
        )
    (CACHE / "tile_report.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
