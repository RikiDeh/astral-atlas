#!/usr/bin/env python3
"""Simulate a moving tracker so the overlay mini-map can be tested without the game.

The script resolves real sample coordinates against the imported chart
manifests (the same ``load_all_regions`` / ``resolve_matches`` path used by
``scripts/run_coord_tracker.py``) and publishes the resulting payloads on a
local WebSocket. It also serves the built web UI with a matching
``app-config.json``, so opening the printed URL shows the compact overlay
following the simulated player through every chart.

Examples:
    .venv/bin/python scripts/simulate_tracker.py            # loop forever
    .venv/bin/python scripts/simulate_tracker.py --check    # print tour only
    .venv/bin/python scripts/simulate_tracker.py --regions main,rinascita,mengzhou
"""

from __future__ import annotations

import argparse
import asyncio
import http.server
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from tracker.coordinates import (
    TILE_SIZE,
    VIRTUAL_MAP_SIZE,
    RegionMeta,
    WorldCoordinate,
    load_all_regions,
    resolve_matches,
)
from tracker.server import TrackerServer

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MAPS = ROOT / "assets" / "appsample_cache" / "maps"
DEFAULT_DIST = ROOT / "web" / "dist"

#: Checkpoints across the charts. Overworld regions come first, then every
#: sub-world, then back to Huanglong to prove the mini-map is not one-way.
DEFAULT_TOUR = (
    "main",
    "rinascita",
    "mengzhou",
    "septimont",
    "beohr",
    "riccioli",
    "roya",
    "sanguis",
    "tethys",
    "vault",
    "avinoleum",
    "fabricatorium",
    "lahai",
    "dimmr",
    "simulacrum",
    "main",
)


@dataclass
class Step:
    requested: str
    world: WorldCoordinate
    payload: dict[str, object]
    primary: str | None
    matches: list[str]


def _checkpoint(meta: RegionMeta) -> WorldCoordinate:
    """Pick a world coordinate safely inside the drawn part of ``meta``."""
    points: list[tuple[float, float]] = []
    if meta.hud_to_chart is not None and meta.hud_to_chart_t is not None:
        affine = (meta.hud_to_chart, meta.hud_to_chart_t)
        px, py = meta.width / 2.0, meta.height / 2.0
        mask_path = Path(meta.mask_path) if meta.mask_path else None
        if mask_path is not None and mask_path.is_file():
            try:
                import cv2
                import numpy as np

                mask = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE)
                if mask is not None and mask.any():
                    binary = (mask > 127).astype(np.uint8)
                    dist = cv2.distanceTransform(binary, cv2.DIST_L2, 5)
                    iy, ix = np.unravel_index(np.argmax(dist), dist.shape)
                    px = (ix + 0.5) / mask.shape[1] * meta.width
                    py = (iy + 0.5) / mask.shape[0] * meta.height
            except Exception:  # noqa: BLE001 - fall back to the chart centre
                pass
        matrix, offset = affine
        try:
            import numpy as np

            a = np.asarray(matrix, dtype=float)
            t = np.asarray(offset, dtype=float)
            solved = np.linalg.solve(a, np.asarray([px, py], dtype=float) - t)
            points.append((float(solved[0]), float(solved[1])))
        except Exception:  # noqa: BLE001 - degenerate affine
            pass
    # Legacy tile-grid fallback.
    gx = ((meta.width / 2.0) / TILE_SIZE - 1.0 + meta.min_x) * VIRTUAL_MAP_SIZE
    gy = ((meta.height / 2.0) / TILE_SIZE - meta.max_y) * VIRTUAL_MAP_SIZE
    points.append((gx, gy))
    # Prefer the first affine-derived point, then legacy.
    x, y = points[0]
    return WorldCoordinate(x=round(x, 2), y=round(y, 2), z=0.0)


def build_tour(
    regions: list[RegionMeta], requested: list[str] | None = None
) -> list[Step]:
    """Resolve one checkpoint per requested chart, tracker-style."""
    by_id = {meta.region: meta for meta in regions}
    names = requested or list(DEFAULT_TOUR)
    missing = [name for name in names if name not in by_id]
    if missing:
        raise SystemExit(
            f"region tidak dikenal: {', '.join(missing)} "
            f"(tersedia: {', '.join(sorted(by_id))})"
        )
    steps: list[Step] = []
    timestamp = time.time()
    for name in names:
        world = _checkpoint(by_id[name])
        matches = resolve_matches(world, regions)
        if not matches:
            payload = {
                "x": None,
                "y": None,
                "world": {"x": world.x, "y": world.y, "z": world.z},
                "confidence": 0.0,
                "state": "SEARCHING",
                "timestamp": timestamp,
                "region": None,
                "matches": [],
            }
            steps.append(Step(name, world, payload, None, []))
            continue
        fix = matches[0]
        payload = {
            "x": round(fix.x, 1),
            "y": round(fix.y, 1),
            "world": {"x": world.x, "y": world.y, "z": world.z},
            "confidence": 0.92,
            "state": "LOCKED",
            "timestamp": timestamp,
            "region": fix.region,
            # Mirrors scripts/run_coord_tracker.py: overworld first, then
            # every overlapping sub-world so the UI can choose.
            "matches": [
                {"region": match.region, "x": round(match.x, 1), "y": round(match.y, 1)}
                for match in matches
            ],
        }
        steps.append(
            Step(
                requested=name,
                world=world,
                payload=payload,
                primary=fix.region,
                matches=[match.region for match in matches],
            )
        )
    return steps


def print_steps(steps: list[Step]) -> None:
    for index, step in enumerate(steps, 1):
        if step.primary is None:
            state = "SEARCHING (outside every chart)"
        else:
            state = f"tracker publishes region={step.primary}"
            if step.primary != step.requested:
                state += f"  [requested {step.requested}; overlap: {', '.join(step.matches)}]"
        print(
            f"{index:2d}. {step.requested:13s} world=({step.world.x:.0f},{step.world.y:.0f}) "
            f"-> x={step.payload['x']} y={step.payload['y']} {state}"
        )


def _ui_handler(dist: Path, tracker_port: int) -> type[http.server.SimpleHTTPRequestHandler]:
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, directory=str(dist), **kwargs)

        def do_GET(self) -> None:  # noqa: N802 - stdlib naming
            route = self.path.split("?", 1)[0]
            if route == "/app-config.json":
                body = json.dumps({"trackerPort": tracker_port}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

        def log_message(self, *_args) -> None:
            return

    return Handler


def _start_ui(
    dist: Path, ui_port: int, tracker_port: int
) -> tuple[http.server.ThreadingHTTPServer, threading.Thread, int]:
    if not (dist / "index.html").is_file():
        raise SystemExit(
            f"web/dist belum ada di {dist} — jalankan `cd web && npm run build` dulu"
        )
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", ui_port), _ui_handler(dist, tracker_port)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, int(server.server_address[1])


async def run(args: argparse.Namespace) -> int:
    regions = load_all_regions(args.maps)
    if not regions:
        raise SystemExit(f"no region manifests in {args.maps}")
    requested = (
        [item.strip() for item in args.regions.split(",") if item.strip()]
        if args.regions
        else None
    )
    steps = build_tour(regions, requested)
    print(f"maps    : {len(regions)} chart dari {args.maps}")
    print(f"titik   : {len(steps)} checkpoint")
    print_steps(steps)
    if args.check:
        return 0

    server = TrackerServer(port=args.port)
    await server.start()
    ui_server: http.server.ThreadingHTTPServer | None = None
    ui_port = None
    if not args.no_ui:
        if args.ui_port == args.port:
            raise SystemExit("--ui-port dan --port harus berbeda")
        ui_server, _thread, ui_port = _start_ui(
            args.dist, args.ui_port, int(server.port)
        )
    print(flush=True)
    print(f"websocket: ws://127.0.0.1:{server.port}", flush=True)
    if ui_port is not None:
        print(
            f"buka overlay di browser: http://127.0.0.1:{ui_port}/?overlay=1\n"
            f"atau UI penuh          : http://127.0.0.1:{ui_port}/",
            flush=True,
        )
    if args.loop:
        print("mode loop aktif, Ctrl-C untuk berhenti", flush=True)
    try:
        while True:
            for index, step in enumerate(steps, 1):
                payload = dict(step.payload)
                payload["timestamp"] = time.time()
                await server.publish(payload)
                target = step.primary or "SEARCHING"
                print(
                    f"[{index:2d}/{len(steps)}] publish {target:13s} "
                    f"({payload['x']}, {payload['y']}) "
                    f"clients={server.client_count}",
                    flush=True,
                )
                await asyncio.sleep(args.dwell)
            if not args.loop:
                break
    except asyncio.CancelledError:
        raise
    finally:
        await server.stop()
        if ui_server is not None:
            ui_server.shutdown()
            ui_server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--maps",
        type=Path,
        default=DEFAULT_MAPS,
        help="folder manifest chart (default: assets/appsample_cache/maps)",
    )
    parser.add_argument(
        "--dist",
        type=Path,
        default=DEFAULT_DIST,
        help="folder UI hasil build (default: web/dist)",
    )
    parser.add_argument(
        "--regions",
        default=None,
        help="daftar region dipisah koma (default: semua chart dalam tur)",
    )
    parser.add_argument("--port", type=int, default=8765, help="port WebSocket (default: 8765)")
    parser.add_argument(
        "--ui-port", type=int, default=17500, help="port UI statis (default: 17500)"
    )
    parser.add_argument(
        "--no-ui", action="store_true", help="jangan jalankan server UI statis"
    )
    parser.add_argument(
        "--dwell", type=float, default=3.0, help="detik per checkpoint (default: 3)"
    )
    parser.add_argument(
        "--no-loop",
        dest="loop",
        action="store_false",
        help="berhenti setelah satu putaran",
    )
    parser.set_defaults(loop=True)
    parser.add_argument(
        "--check",
        action="store_true",
        help="hanya cetak hasil resolusi tiap checkpoint lalu keluar",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
