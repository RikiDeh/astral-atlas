#!/usr/bin/env python3
"""Live tracker driven by OCR of the in-game coordinate overlay.

Unlike the minimap template matcher, this reads the ``X,Y,Z`` readout that the
game (or its overlay) draws at the bottom-left, maps it onto the stitched
region tiles, and streams ``{x, y, confidence, state, timestamp, region}`` over
the same WebSocket the web UI already consumes.

Because that readout sits *above* the game window it is only present in a
full-screen capture, so this uses ``grim`` (the game must be the frontmost
window while playing).

Example:
    python scripts/run_coord_tracker.py --duration 120
    python scripts/run_coord_tracker.py --image frame.png --once
"""

from __future__ import annotations

import argparse
import asyncio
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
    load_overworld_regions,
    parse_coordinate_text,
    resolve_overworld_fix,
)
from tracker.server import ServerError, TrackerServer  # noqa: E402

# Bottom-left coordinate band in a 1920x1080 frame (scaled proportionally).
BAND = (1035, 1080, 0, 780)


def grab_screen() -> cv2.Mat | None:
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        path = Path(handle.name)
    try:
        subprocess.run(["grim", str(path)], check=True, capture_output=True)
        return cv2.imread(str(path))
    except (subprocess.CalledProcessError, OSError):
        return None
    finally:
        path.unlink(missing_ok=True)


def crop_band(image: cv2.Mat) -> cv2.Mat:
    height, width = image.shape[:2]
    y0, y1, x0, x1 = BAND
    y0, y1 = int(y0 * height / 1080.0), int(y1 * height / 1080.0)
    x0, x1 = int(x0 * width / 1920.0), int(x1 * width / 1920.0)
    band = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    band = cv2.createCLAHE(clipLimit=4.0, tileGridSize=(8, 2)).apply(band)
    band = 255 - band
    band = cv2.resize(band, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(band, cv2.COLOR_GRAY2BGR)


def read_fix(engine, image, regions):
    result, _ = engine(crop_band(image))
    if not result:
        return None, "", 0.0
    text = " ".join(entry[1] for entry in result)
    score = max(float(entry[2]) for entry in result)
    coord = parse_coordinate_text(text)
    fix = resolve_overworld_fix(coord, regions) if coord is not None else None
    return fix, text, score


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument("--maps", type=Path, default=ROOT / "assets" / "maps")
    parser.add_argument("--fps", type=float, default=2.5)
    parser.add_argument("--duration", type=float, default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--no-server", action="store_true")
    parser.add_argument("--once", action="store_true", help="Single frame, then exit")
    parser.add_argument("--image", type=Path, default=None, help="Test a saved frame")
    return parser


async def run(args: argparse.Namespace) -> int:
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        raise SystemExit(
            "RapidOCR missing: pip install rapidocr-onnxruntime"
        ) from None

    config = AppConfig.load_or_default(args.config)
    regions = load_overworld_regions(args.maps)
    if not regions:
        raise SystemExit(f"no region manifests in {args.maps}")
    engine = RapidOCR()

    image = cv2.imread(str(args.image)) if args.image is not None else None
    if args.image is not None and image is None:
        raise SystemExit(f"cannot read {args.image}")

    host = args.host if args.host is not None else config.server.host
    port = args.port if args.port is not None else config.server.port
    server = None if args.no_server else TrackerServer(host, port)
    period = 1.0 / args.fps if args.fps > 0 else 0.4
    deadline = time.monotonic() + args.duration if args.duration else None

    if server is not None:
        await server.start()
        print(f"websocket: ws://{host}:{server.port}", flush=True)
    print(f"maps     : {len(regions)} overworld regions | fps={args.fps}", flush=True)

    last_state = None
    try:
        while True:
            started = time.monotonic()
            frame = image if image is not None else grab_screen()
            timestamp = time.time()
            if frame is None:
                fix, text, score = None, "", 0.0
            else:
                fix, text, score = read_fix(engine, frame, regions)

            if fix is not None:
                payload = {
                    "x": round(fix.x, 1),
                    "y": round(fix.y, 1),
                    "confidence": round(min(1.0, max(score, 0.0)), 3),
                    "state": "LOCKED",
                    "timestamp": timestamp,
                    "region": fix.region,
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

            if payload["state"] != last_state:
                stamp = time.strftime("%H:%M:%S", time.localtime(timestamp))
                if fix is not None:
                    print(
                        f"[{stamp}] LOCKED    {fix.region} "
                        f"x={fix.x:.0f} y={fix.y:.0f} conf={score:.2f} | {text}",
                        flush=True,
                    )
                else:
                    print(f"[{stamp}] SEARCHING | {text!r}", flush=True)
                last_state = payload["state"]

            if args.once or (args.image is not None and args.duration is None):
                break
            if deadline is not None and time.monotonic() >= deadline:
                break
            remaining = period - (time.monotonic() - started)
            await asyncio.sleep(max(0.0, remaining))
        return 0
    finally:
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
