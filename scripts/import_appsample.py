"""Decode the appsample marker bundle into plain JSON.

The appsample bundle stores coordinates as digits that must be re-mapped
through the product of the `code` factors before they are usable.  This script
performs that decode once and writes a stable cache so the rest of the import
pipeline can work with ordinary floats.

Inputs (all in ``assets/appsample_cache``, git-ignored):
  markers_all.v3.json  raw bundle downloaded from game-data
  map_configs.json     per-map tile configs extracted from the site JS
  marker_names.json    type id -> English marker name
  region_names.json    map id -> English map name

Output:
  markers.json         decoded marker rows
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "assets" / "appsample_cache"


def decode_map(code: int, factors: list[int]) -> dict[str, str]:
    """Build the digit substitution table for one bundle code."""
    product = 1
    for factor in factors:
        product *= factor
    digits = "0" + str(product)
    # Position of each digit in the product string is the real digit.
    return {digit: str(index) for index, digit in enumerate(digits)}


def decode_value(value: float | int | str, table: dict[str, str]) -> float:
    text = str(value)
    out = "".join(table.get(ch, ch) if ch not in ".-" else ch for ch in text)
    return float(out)


def main() -> None:
    bundle = json.loads((CACHE / "markers_all.v3.json").read_text())
    configs = json.loads((CACHE / "map_configs.json").read_text())
    names = json.loads((CACHE / "marker_names.json").read_text())

    code = int(bundle.get("code") or 0)
    # Factor table mirrored from the appsample bundle (`codes` in _app.js).
    factors_by_code = {
        1: [4463, 127, 3, 3, 2, 31],
        2: [2, 3, 3, 3, 7, 11, 67, 773],
        3: [3, 3, 3, 7, 11, 67, 773],
    }
    factors = bundle.get("factors") or factors_by_code.get(code)
    if not factors:
        raise SystemExit(f"no factor table for bundle code {code}")
    table = decode_map(code, factors)
    headers = bundle["headers"]
    index = {name: i for i, name in enumerate(headers)}

    rows: list[dict[str, object]] = []
    per_map: dict[int, int] = defaultdict(int)
    for raw in bundle["data"]:
        marker_id = raw[index["id"]]
        lng = decode_value(raw[index["lng"]], table)
        lat = decode_value(raw[index["lat"]], table)
        row = {
            "id": str(marker_id),
            "type": raw[index["type"]],
            "rawType": raw[index["rawType"]],
            "mid": int(raw[index["mid"]]),
            "level": int(raw[index["level"]]),
            "lng": lng,
            "lat": lat,
            "desc": raw[index["desc"]] or "",
        }
        row["name"] = names.get(row["type"], row["type"])
        rows.append(row)
        per_map[row["mid"]] += 1

    payload = {
        "table": table,
        "maps": {
            mid: {
                "key": cfg["key"],
                "url": cfg["url"],
                "minZoom": cfg["minZoom"],
                "maxZoom": cfg["maxZoom"],
                "tileBounds": cfg.get("tileBounds"),
                "count": per_map.get(int(mid), 0),
            }
            for mid, cfg in configs.items()
        },
        "markers": rows,
    }
    out = CACHE / "markers.json"
    out.write_text(json.dumps(payload, ensure_ascii=False))
    print(f"wrote {out} ({len(rows)} markers across {len(per_map)} maps)")
    for mid in sorted(per_map):
        print(f"  mid {mid:2} {configs[str(mid)]['key']:26} {per_map[mid]:5}")


if __name__ == "__main__":
    main()
