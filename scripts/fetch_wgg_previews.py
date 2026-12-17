"""Download wuthering.gg z3 map previews for alignment / marker ground truth.

Each wgg map fits the whole region into 2048x2048 px at zoom 3 (8x8 tiles).
Output: assets/appsample_cache/wgg/previews/<slug>_z3.png
"""

from __future__ import annotations

import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
WGG = ROOT / "assets" / "appsample_cache" / "wgg"
PREVIEWS = WGG / "previews"

# route slug in wgg_data.json -> preview file name (matches our chart slugs)
PREVIEW_NAMES = {
    "main": "main",
    "tethys-deep": "tethys",
    "rinascita": "rinascita",
    "riccioli-island": "riccioli",
    "vault-underground": "vault",
    "beohr-waters": "beohr",
    "avinoleum": "avinoleum",
    "septimont": "septimont",
    "fabricatorium": "fabricatorium",
    "sanguis": "sanguis",
    "lahai-roi": "lahai",
    "roya-frostlands": "roya",
    "dimmr-plains": "dimmr",
    "mengzhou": "mengzhou",
    "simulacrum-nexus": "simulacrum",
}


def fetch(tile_path: str, dest: Path) -> bytes | None:
    if dest.exists():
        return dest.read_bytes()
    try:
        req = urllib.request.Request(
            f"https://wuthering.gg{tile_path}",
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://wuthering.gg/map"},
        )
        data = urllib.request.urlopen(req, timeout=25).read()
        dest.write_bytes(data)
        return data
    except Exception:
        return None


def main() -> None:
    data = json.loads((WGG / "wgg_data.json").read_text())
    PREVIEWS.mkdir(parents=True, exist_ok=True)
    tile_cache = WGG / "tiles"
    for route, info in data.items():
        slug = PREVIEW_NAMES.get(route)
        if slug is None:
            continue
        pattern = info["tile"]
        tasks = []
        for x in range(8):
            for y in range(8):
                path = pattern.format(z=3, x=x, y=y)
                dest = tile_cache / slug / f"{x}_{y}.png"
                dest.parent.mkdir(parents=True, exist_ok=True)
                tasks.append((path, dest))
        with ThreadPoolExecutor(max_workers=16) as pool:
            datas = list(pool.map(lambda item: fetch(*item), tasks))
        canvas = Image.new("RGBA", (2048, 2048), (0, 0, 0, 0))
        ok = 0
        idx = 0
        for x in range(8):
            for y in range(8):
                data_bytes = datas[idx]
                idx += 1
                if not data_bytes:
                    continue
                try:
                    import io

                    im = Image.open(io.BytesIO(data_bytes)).convert("RGBA")
                    canvas.paste(im, (x * 256, y * 256))
                    ok += 1
                except Exception:
                    continue
        # Flatten transparency onto black like a browser canvas.
        flat = Image.new("RGB", (2048, 2048), (0, 0, 0))
        flat.paste(canvas, mask=canvas.split()[3])
        flat.save(PREVIEWS / f"{slug}_z3.png")
        print(route, "->", slug, "tiles ok", ok)


if __name__ == "__main__":
    main()
