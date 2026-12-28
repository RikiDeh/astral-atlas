#!/usr/bin/env python3
"""Refresh the local appsample-derived assets after a game patch.

A WuWa patch can add a region or move markers. Everything this project needs
from appsample is derivable from three public sources:

* ``markers_all.v3.json``  - marker bundle (game-data.lemonapi.com)
* ``api/markerNames.json`` - type id -> English marker name
* the site's Next.js bundle - per-map tile URL/zoom/bounds, marker category
  tables and English region names (parsed with plain regex; no browser)

This script downloads those sources into ``assets/appsample_cache`` and can
then run the existing pipeline in order:

    1. metadata refresh (this script)
    2. scripts/import_appsample.py          decode markers.json
    3. scripts/fetch_appsample_tiles.py     download tiles + stitch charts
    4. scripts/align_appsample_regions.py   chart -> HUD affine
    5. scripts/build_web_regions.py --all   tiles/markers/regions for the UI

Steps 2-5 are heavy (hundreds of MB, minutes); pass ``--run`` to execute them
after the metadata refresh, or run them yourself. Everything lands in the
git-ignored ``assets/`` tree; nothing is committed.

Examples:
    python scripts/update_appsample_assets.py --check
    python scripts/update_appsample_assets.py
    python scripts/update_appsample_assets.py --run
    python scripts/update_appsample_assets.py --run --from-step 5
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CACHE = ROOT / "assets" / "appsample_cache"

SITE_BASE = "https://wuthering-waves-map.appsample.com"
MARKERS_URLS = (
    "https://game-data.lemonapi.com/ww/markers_all.v3.json",
    "https://game-data.b-cdn.net/ww/markers_all.v3.json",
)
MARKER_NAMES_URL = SITE_BASE + "/api/markerNames.json"

HEADERS = {"User-Agent": "Mozilla/5.0 (wuwa-live-map asset updater)"}

#: Category keys the UI knows, in the order appsample lists them.
KNOWN_CATEGORIES = ("featured", "battle", "material", "mineral", "monster", "others")

#: Pipeline steps after the metadata refresh (label, script, arguments).
PIPELINE: list[tuple[str, str, list[str]]] = [
    ("decode markers", "scripts/import_appsample.py", []),
    ("download tiles + charts", "scripts/fetch_appsample_tiles.py", []),
    ("align charts to HUD", "scripts/align_appsample_regions.py", []),
    (
        "build web maps",
        "scripts/build_web_regions.py",
        ["--all"],
    ),
]


class UpdateError(RuntimeError):
    """Raised when a remote source cannot be fetched or parsed."""


_RETRYABLE_HTTP = (429, 500, 502, 503, 504)


def fetch_text(url: str, timeout: float = 40.0, attempts: int = 3) -> str:
    last_error: Exception | None = None
    for attempt in range(max(1, attempts)):
        request = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", errors="replace")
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


def fetch_json(url: str, timeout: float = 40.0) -> Any:
    return json.loads(fetch_text(url, timeout=timeout))


def fetch_marker_bundle() -> tuple[dict[str, Any], str]:
    """Download the marker bundle, falling back to the mirror."""
    errors: list[str] = []
    for url in MARKERS_URLS:
        try:
            bundle = fetch_json(url)
        except Exception as exc:  # noqa: BLE001 - try the next mirror
            errors.append(f"{url}: {exc}")
            continue
        if not isinstance(bundle, dict) or "data" not in bundle:
            errors.append(f"{url}: not a marker bundle")
            continue
        return bundle, url
    raise UpdateError("cannot download the marker bundle:\n  " + "\n  ".join(errors))


def parse_region_names(js: str) -> dict[str, str]:
    """Extract the English map names from the site's ``_app`` chunk.

    The site embeds a JSON blob like ``JSON.parse('{"zh":{},"en":{"1":"Huanglong",...}}')``.
    Returns ``{"1": "Huanglong", ...}``; empty when the blob is missing.
    """
    for match in re.finditer(r"JSON\.parse\('", js):
        scanned = _scan_js_string(js, match.end() - 1)
        if scanned is None:
            continue
        raw, _end = scanned
        if '"Huanglong"' not in raw:
            continue
        try:
            data = json.loads(js_unescape(raw))
        except ValueError:
            continue
        english = data.get("en")
        if isinstance(english, dict) and "1" in english:
            return {str(key): str(value) for key, value in english.items()}
    return {}


def _js_object_end(js: str, start: int) -> int | None:
    """Index just past the ``{...}`` that starts at ``start`` (string aware)."""
    depth = 0
    quote: str | None = None
    escaped = False
    for index in range(start, len(js)):
        char = js[index]
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in "\"'":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index + 1
    return None


def parse_map_configs(js: str) -> dict[str, dict[str, Any]]:
    """Extract per-map tile configs from the site's map table.

    The table is a JS object literal ``{1:{mid:1,wid:1,url:"...",key:"main",
    zoom:13,minZoom:11,maxZoom:15,tileBounds:{...},category:{...}}, ...}``.
    Only the scalar fields the pipeline needs are parsed; the category tables
    come from :func:`parse_map_categories`.
    """
    configs: dict[str, dict[str, Any]] = {}
    for match in re.finditer(
        r'(\d+):\{mid:(\d+),wid:\d+,url:"([^"]+)",.*?key:"([^"]+)",'
        r'zoom:(\d+),mobiZoom:\d+,minZoom:(\d+),maxZoom:(\d+)',
        js,
    ):
        mid, _mid2, url, key, zoom, min_zoom, max_zoom = match.groups()
        entry: dict[str, Any] = {
            "mid": int(mid),
            "key": key,
            "url": url,
            "minZoom": int(min_zoom),
            "maxZoom": int(max_zoom),
            "zoom": int(zoom),
            "tileBounds": None,
        }
        # Look ahead for a tileBounds object inside this entry.
        window = js[match.end() : match.end() + 900]
        bounds_match = re.search(r"tileBounds:(\{)", window)
        if bounds_match:
            start = match.end() + bounds_match.start(1)
            end = _js_object_end(js, start)
            if end is not None:
                literal = js[start:end]
                bounds: dict[str, dict[str, int]] = {}
                for zoom_key, body in re.findall(r"(\d+):\{([^{}]*)\}", literal):
                    values = dict(re.findall(r"(minX|maxX|minY|maxY):(-?\d+)", body))
                    if len(values) == 4:
                        bounds[zoom_key] = {k: int(v) for k, v in values.items()}
                if bounds:
                    entry["tileBounds"] = bounds
        configs[mid] = entry
    return configs


def js_unescape(raw: str) -> str:
    """Decode a JS string literal body (``\\xNN``, ``\\uNNNN``, ``\\'`` ...)."""
    out: list[str] = []
    index = 0
    length = len(raw)
    while index < length:
        char = raw[index]
        if char != "\\":
            out.append(char)
            index += 1
            continue
        if index + 1 >= length:
            break
        nxt = raw[index + 1]
        if nxt == "x" and index + 3 < length:
            out.append(chr(int(raw[index + 2 : index + 4], 16)))
            index += 4
        elif nxt == "u" and index + 2 < length:
            if raw[index + 2] == "{":
                end = raw.find("}", index + 3)
                out.append(chr(int(raw[index + 3 : end], 16)))
                index = end + 1
            elif index + 5 < length:
                out.append(chr(int(raw[index + 2 : index + 6], 16)))
                index += 6
            else:
                index += 2
        elif nxt in "nrtbf":
            out.append({"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}[nxt])
            index += 2
        elif nxt == "0":
            out.append("\0")
            index += 2
        elif nxt == "\n":
            index += 2
        else:
            out.append(nxt)
            index += 2
    return "".join(out)


def _scan_js_string(js: str, start: int) -> tuple[str, int] | None:
    """Read a single-quoted JS string starting at ``start`` (the quote)."""
    if start >= len(js) or js[start] != "'":
        return None
    parts: list[str] = []
    index = start + 1
    while index < len(js):
        char = js[index]
        if char == "\\":
            parts.append(js[index : index + 2])
            index += 2
            continue
        if char == "'":
            return "".join(parts), index + 1
        parts.append(char)
        index += 1
    return None


def parse_monster_names(js: str) -> dict[str, str]:
    """Extract the monster-name table the site keeps outside ``markerNames.json``.

    The site embeds a second ``JSON.parse('{"en":{"z201":"Vanguard Junrock",...}}')``
    blob for echo/monster names (the API only covers the other 88 types). The
    literal uses JS escapes (``\\xNN``, ``\\'``) that must be decoded before
    ``json.loads``.
    """
    for match in re.finditer(r"JSON\.parse\('", js):
        scanned = _scan_js_string(js, match.end() - 1)
        if scanned is None:
            continue
        raw, _end = scanned
        if '"z201"' not in raw:
            continue
        try:
            data = json.loads(js_unescape(raw))
        except ValueError:
            continue
        english = data.get("en")
        if isinstance(english, dict) and "z201" in english:
            return {str(key): str(value) for key, value in english.items()}
    return {}


def parse_map_categories(js: str, monster_names: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    """Extract the per-map category tables (``featured``, ``battle`` ...).

    Most maps list plain arrays of type ids. The ``main`` map builds three
    categories programmatically inside an IIFE:

    * ``material`` comes from a local ``e = [...]`` array,
    * ``others`` is ``Array(63).fill(0).map((e,t)=>"z".concat(101+t)).filter(t=>!e.includes(t))``,
    * ``monster`` is ``Object.keys(o.en).filter(e=>"z251"!==e)``.

    The programmatic ones are replicated here from ``monster_names`` (the
    merged marker-name table), so a refreshed cache matches what the site shows.
    """
    categories: dict[str, dict[str, Any]] = {}
    entries = list(
        re.finditer(
            r'(\d+):\{mid:(\d+),wid:\d+,url:"([^"]+)",.*?key:"([^"]+)"',
            js,
        )
    )
    for index, match in enumerate(entries):
        mid = match.group(1)
        key = match.group(4)
        end = entries[index + 1].start() if index + 1 < len(entries) else len(js)
        segment = js[match.end() : end]
        category_at = segment.find("category:")
        if category_at == -1:
            continue
        body = segment[category_at + len("category:") :]
        found: dict[str, list[str]] = {}

        if body.lstrip().startswith("(()=>"):
            # IIFE form (main): local arrays + Array().fill().map() + Object.keys().
            array_vars: dict[str, list[str]] = {}
            for var, array_body in re.findall(r"(\w+)=\[([^\]]*)\]", body):
                ids = re.findall(r'"(z\d+)"', array_body)
                if ids:
                    array_vars[var] = ids
            for name, value in re.findall(r"(\w+):(\w+)(?=[,}])", body):
                if name in KNOWN_CATEGORIES and value in array_vars:
                    found.setdefault(name, []).extend(array_vars[value])
            for name, array_body in re.findall(r"(\w+):\[([^\]]*)\]", body):
                if name not in KNOWN_CATEGORIES:
                    continue
                ids = re.findall(r'"(z\d+)"', array_body)
                if ids:
                    found.setdefault(name, []).extend(ids)
            material = found.get("material", [])
            if re.search(r"others:Array\(63\)\.fill\(0\)\.map", body):
                generated = [f"z{101 + offset}" for offset in range(63)]
                found["others"] = [item for item in generated if item not in material]
            if monster_names and re.search(r"monster:Object\.keys\(", body):
                excluded = re.findall(r'filter\(\w+=>"?(z\d+)"?!==', body)
                excluded_set = set(excluded)
                found["monster"] = [
                    item for item in monster_names if item not in excluded_set
                ]
        else:
            if body.lstrip().startswith("{"):
                start = match.end() + category_at + len("category:") + body.find("{")
                end_index = _js_object_end(js, start)
                body = js[start:end_index] if end_index else body
            for name, array_body in re.findall(r"(\w+):\[([^\]]*)\]", body):
                if name not in KNOWN_CATEGORIES:
                    continue
                ids = re.findall(r'"(z\d+)"', array_body)
                if ids:
                    found.setdefault(name, []).extend(ids)

        if found:
            categories[mid] = {
                "mid": int(mid),
                "key": key,
                "category": found,
            }
    return categories


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def refresh_metadata(cache_dir: Path = CACHE, *, dry_run: bool = False) -> dict[str, Any]:
    """Download the appsample metadata files; returns a small report."""
    report: dict[str, Any] = {"files": [], "maps": 0, "markers": 0, "marker_types": 0}
    bundle, source = fetch_marker_bundle()
    names_payload = fetch_json(MARKER_NAMES_URL)
    names = names_payload.get("en") if isinstance(names_payload, dict) else None
    if not isinstance(names, dict):
        raise UpdateError("markerNames.json has no 'en' table")

    html = fetch_text(SITE_BASE + "/")
    chunks = sorted(set(re.findall(r"/_next/static/chunks/[^\"']+\.js", html)))
    if not chunks:
        raise UpdateError("cannot find the site's JS chunks")
    app_chunk = next((chunk for chunk in chunks if "/_app" in chunk), None)
    if app_chunk is None:
        raise UpdateError("cannot find the site's _app chunk")
    js = fetch_text(SITE_BASE + app_chunk)

    configs = parse_map_configs(js)
    region_names = parse_region_names(js)
    # The site keeps echo/monster names in a second blob outside the API; the
    # merged table is what build_web_regions expects (all marker types named).
    monster_names = parse_monster_names(js)
    merged_names = dict(names)
    for key, value in monster_names.items():
        merged_names.setdefault(key, value)
    categories = parse_map_categories(js, monster_names)
    if not configs:
        raise UpdateError("cannot parse the map table from the site bundle")

    report.update(
        {
            "source": source,
            "app_chunk": app_chunk,
            "maps": len(configs),
            "markers": len(bundle.get("data") or []),
            "marker_types": len(merged_names),
            "monster_types": len(monster_names),
            "region_names": len(region_names),
            "category_maps": len(categories),
        }
    )
    if dry_run:
        return report

    _write_json(cache_dir / "markers_all.v3.json", bundle)
    _write_json(cache_dir / "map_configs.json", configs)
    _write_json(cache_dir / "marker_names.json", merged_names)
    if region_names:
        _write_json(cache_dir / "region_names.json", region_names)
    if categories:
        _write_json(cache_dir / "map_categories.json", categories)
    report["files"] = [
        "markers_all.v3.json",
        "map_configs.json",
        "marker_names.json",
        "region_names.json",
        "map_categories.json",
    ]
    return report


def run_pipeline(from_step: int = 1, *, dry_run: bool = False) -> int:
    """Run the asset pipeline steps from ``from_step`` (1-based)."""
    python = sys.executable
    for index, (label, script, args) in enumerate(PIPELINE, start=1):
        if index < from_step:
            continue
        path = ROOT / script
        if not path.is_file():
            print(f"error: missing pipeline script {path}", file=sys.stderr)
            return 1
        command = [python, str(path), *args]
        print(f"\n[{index}/{len(PIPELINE)}] {label}: {' '.join(command)}", flush=True)
        if dry_run:
            continue
        result = subprocess.run(command, cwd=str(ROOT), check=False)
        if result.returncode != 0:
            print(f"error: step {index} ({label}) failed with exit {result.returncode}", file=sys.stderr)
            return result.returncode
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="only download and report the metadata, without writing files",
    )
    parser.add_argument(
        "--run",
        action="store_true",
        help="run the heavy pipeline steps after refreshing metadata",
    )
    parser.add_argument(
        "--from-step",
        type=int,
        default=1,
        choices=range(1, len(PIPELINE) + 1),
        metavar="N",
        help="skip pipeline steps before N (1=decode, 2=tiles, 3=align, 4=web)",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=CACHE,
        help="apps-sample cache directory (default: assets/appsample_cache)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = refresh_metadata(args.cache_dir, dry_run=args.check)
    except UpdateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"metadata: {report['maps']} maps | {report['markers']} markers | "
        f"{report['marker_types']} marker types | {report['region_names']} region names | "
        f"{report['category_maps']} category tables"
    )
    if report.get("source"):
        print(f"source  : {report['source']}")
    if args.check:
        print("check   : no files written (--check)")
        return 0
    for name in report["files"]:
        print(f"wrote   : {args.cache_dir / name}")
    if args.run:
        return run_pipeline(args.from_step)
    print("\nNext: run the pipeline with --run, or step by step:")
    for index, (label, script, extra) in enumerate(PIPELINE, start=1):
        print(f"  {index}. python {script} {' '.join(extra)}   # {label}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
