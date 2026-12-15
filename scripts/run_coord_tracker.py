#!/usr/bin/env python3
"""Live tracker driven by OCR of the in-game coordinate readout.

Reads the ``X,Y,Z`` number at the bottom-left and streams
``{x, y, confidence, state, timestamp, region}`` over the WebSocket, mapped onto
the clean region tiles.

Capture backends:

* ``portal`` (default): grabs only the bottom-left band from the WuWa *window*
  surface. Works even when the game is behind another window / on another
  workspace — always-on, like the minimap tracker.
* ``grim``: full-screen capture (only while the game is the visible window).

The small stylised font is noisy, so the reader takes the left-most text box
that contains a comma (the ``X,Y`` pair) and a jump filter drops implausible
reads, holding the last good fix briefly.

Example:
    python scripts/run_coord_tracker.py --backend portal --duration 300
"""

from __future__ import annotations

import argparse
import asyncio
import math
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.config import AppConfig  # noqa: E402
from tracker.coordinates import (  # noqa: E402
    WorldCoordinate,
    load_all_regions,
    parse_coordinate_text,
    resolve_fix,
)
from tracker.geometry import Region  # noqa: E402
from tracker.server import ServerError, TrackerServer  # noqa: E402

# Coordinate band in a 1920x1080 frame (y0, y1, x0, x1). x is kept narrow so
# the trailing date/time does not merge with the coordinates.
BAND = (1030, 1080, 0, 360)
MAX_JUMP = 1500.0  # world units between accepted fixes (drops sign-flip reads)
HOLD_SECONDS = 6.0  # keep the last fix this long after OCR stops agreeing

_XY_RE = re.compile(r"(-?\d+)\s*,\s*(-?\d+)")
_NUM_RE = re.compile(r"-?\d+")


def preprocess_band(band_bgr):
    # Invert only (no CLAHE): CLAHE was erasing the leading minus stroke.
    gray = cv2.cvtColor(band_bgr, cv2.COLOR_BGR2GRAY)
    gray = 255 - gray
    gray = cv2.resize(gray, None, fx=5, fy=5, interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def grab_full_screen():
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        path = Path(handle.name)
    try:
        subprocess.run(["grim", str(path)], check=True, capture_output=True)
        return cv2.imread(str(path))
    except (subprocess.CalledProcessError, OSError):
        return None
    finally:
        path.unlink(missing_ok=True)


def band_from_full(image):
    height, width = image.shape[:2]
    y0, y1, x0, x1 = BAND
    return image[int(y0 * height / 1080):int(y1 * height / 1080), int(x0 * width / 1920):int(x1 * width / 1920)]


def parse_xy(text_or_boxes):
    """Return (x, y) from the leftmost comma-bearing box, else first numbers."""
    if isinstance(text_or_boxes, list):
        boxes = sorted(
            text_or_boxes,
            key=lambda entry: min(point[0] for point in entry[0]),
        )
        for entry in boxes:
            match = _XY_RE.search(entry[1])
            if match:
                return float(match.group(1)), float(match.group(2))
        text = " ".join(entry[1] for entry in boxes)
    else:
        text = text_or_boxes
    match = _XY_RE.search(text)
    if match:
        return float(match.group(1)), float(match.group(2))
    numbers = _NUM_RE.findall(text)
    if len(numbers) >= 2:
        return float(numbers[0]), float(numbers[1])
    return None


def read_xy(engine, band_bgr):
    result, _ = engine(preprocess_band(band_bgr))
    if not result:
        return None, "", 0.0
    text = " ".join(entry[1] for entry in result)
    score = max(float(entry[2]) for entry in result)
    return parse_xy(result), text, score


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument("--maps", type=Path, default=ROOT / "assets" / "maps")
    parser.add_argument("--backend", choices=("portal", "grim"), default="portal")
    parser.add_argument("--fps", type=float, default=2.5)
    parser.add_argument("--duration", type=float, default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--no-server", action="store_true")
    parser.add_argument("--once", action="store_true", help="Single frame, then exit")
    parser.add_argument("--image", type=Path, default=None, help="Test a saved full frame")
    return parser


async def run(args: argparse.Namespace) -> int:
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        raise SystemExit("RapidOCR missing: pip install rapidocr-onnxruntime") from None

    config = AppConfig.load_or_default(args.config)
    regions = load_all_regions(args.maps)
    if not regions:
        raise SystemExit(f"no region manifests in {args.maps}")
    engine = RapidOCR()

    portal = None
    band_region = None
    if args.image is None and args.backend == "portal":
        from tracker.capture.portal_backend import PortalBackend

        portal = PortalBackend()
        portal.start()
        size = portal.screen_size()
        sx, sy = size.width / 1920.0, size.height / 1080.0
        y0, y1, x0, x1 = BAND
        band_region = Region(
            x=int(x0 * sx),
            y=int(y0 * sy),
            width=max(1, int((x1 - x0) * sx)),
            height=max(1, int((y1 - y0) * sy)),
        )

    image = cv2.imread(str(args.image)) if args.image is not None else None
    if args.image is not None and image is None:
        if portal is not None:
            portal.stop()
        raise SystemExit(f"cannot read {args.image}")

    host = args.host if args.host is not None else config.server.host
    port = args.port if args.port is not None else config.server.port
    server = None if args.no_server else TrackerServer(host, port)
    period = 1.0 / args.fps if args.fps > 0 else 0.4
    deadline = time.monotonic() + args.duration if args.duration else None

    if portal is not None:
        print(f"backend  : portal band {band_region.to_dict()}", flush=True)
    if server is not None:
        await server.start()
        print(f"websocket: ws://{host}:{server.port}", flush=True)
    print(f"maps     : {len(regions)} regions | fps={args.fps}", flush=True)

    last_xy: tuple[float, float] | None = None
    last_fix = None
    last_fix_time = 0.0

    try:
        def read_frame():
            if image is not None:
                band = band_from_full(image)
            elif portal is not None:
                band = portal.grab(band_region).image
            else:
                full = grab_full_screen()
                band = band_from_full(full) if full is not None else None
            if band is None:
                return None, "", 0.0
            return read_xy(engine, band)

        while True:
            started = time.monotonic()
            timestamp = time.time()
            try:
                # OCR is blocking; run it off the event loop so the WebSocket
                # server keeps accepting clients during the first (slow) model
                # load and each frame.
                xy, text, score = await asyncio.to_thread(read_frame)
            except Exception as exc:  # noqa: BLE001 - keep tracking through hiccups
                xy, text, score = None, "", 0.0
                print(f"  capture error: {exc}", flush=True)

            accepted = False
            if xy is not None and (
                last_xy is None or math.dist(xy, last_xy) <= MAX_JUMP
            ):
                fix = resolve_fix(WorldCoordinate(xy[0], xy[1], 0.0), regions)
                if fix is not None:
                    accepted = True
                    last_xy = xy
                    last_fix = fix
                    last_fix_time = timestamp
                else:
                    coord = parse_coordinate_text(text)
                    if coord is not None:
                        fix = resolve_fix(coord, regions)
                        if fix is not None:
                            accepted = True
                            last_xy = (coord.x, coord.y)
                            last_fix = fix
                            last_fix_time = timestamp

            if accepted and last_fix is not None:
                payload = {
                    "x": round(last_fix.x, 1),
                    "y": round(last_fix.y, 1),
                    "confidence": round(min(1.0, max(score, 0.0)), 3),
                    "state": "LOCKED",
                    "timestamp": timestamp,
                    "region": last_fix.region,
                }
            elif last_fix is not None and timestamp - last_fix_time <= HOLD_SECONDS:
                payload = {
                    "x": round(last_fix.x, 1),
                    "y": round(last_fix.y, 1),
                    "confidence": 0.0,
                    "state": "PAUSED",
                    "timestamp": timestamp,
                    "region": last_fix.region,
                }
            else:
                payload = {
                    "x": None,
                    "y": None,
                    "confidence": 0.0,
                    "state": "SEARCHING",
                    "timestamp": timestamp,
                    "region": None,
                }

            if server is not None:
                await server.publish(payload)

            stamp = time.strftime("%H:%M:%S", time.localtime(timestamp))
            print(
                f"[{stamp}] {payload['state']:<9} region={payload['region']} "
                f"x={payload['x']} y={payload['y']} conf={payload['confidence']} | {text[:44]!r}",
                flush=True,
            )
            if args.once or (args.image is not None and args.duration is None):
                break
            if deadline is not None and time.monotonic() >= deadline:
                break
            remaining = period - (time.monotonic() - started)
            await asyncio.sleep(max(0.0, remaining))
        return 0
    finally:
        if portal is not None:
            portal.stop()
        if server is not None:
            await server.stop()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run(args))
    except ServerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
