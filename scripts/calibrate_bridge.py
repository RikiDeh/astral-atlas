#!/usr/bin/env python3
"""Calibrate the in-game-screenshot <-> world-coordinate bridge.

While the game is focused (so the coordinate overlay is visible), this runs two
position sources per frame:

  * portal window capture -> minimap template match -> pixel in the reference
    in-game map (``sample_map_zoom_in.png``),
  * grim full-screen -> OCR -> world coordinate ``X,Y``.

The collected (screenshot px, world coord) pairs are fitted to an affine
transform and saved. Afterwards the window tracker can map its reference-map
position onto the clean regions without the game being focused.

Example:
    python scripts/calibrate_bridge.py --duration 40
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.bridge import BridgeError, fit_bridge, save_bridge  # noqa: E402
from tracker.capture.portal_backend import PortalBackend  # noqa: E402
from tracker.config import AppConfig  # noqa: E402
from tracker.coordinates import parse_coordinate_text  # noqa: E402
from tracker.cv import MapMatcher, MatchingError  # noqa: E402
from tracker.imageio import read_image  # noqa: E402

BAND = (1035, 1080, 0, 780)


def grab_screen():
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        path = Path(handle.name)
    try:
        subprocess.run(["grim", str(path)], check=True, capture_output=True)
        return cv2.imread(str(path))
    except (subprocess.CalledProcessError, OSError):
        return None
    finally:
        path.unlink(missing_ok=True)


def read_world(engine, image):
    if image is None:
        return None
    height, width = image.shape[:2]
    y0, y1, x0, x1 = BAND
    band = image[int(y0 * height / 1080):y1, int(x0 * width / 1920):x1]
    gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
    gray = cv2.createCLAHE(clipLimit=4.0, tileGridSize=(8, 2)).apply(gray)
    gray = cv2.resize(255 - gray, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    result, _ = engine(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR))
    if not result:
        return None
    return parse_coordinate_text(" ".join(entry[1] for entry in result))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument("--map", type=Path, default=ROOT / "assets" / "sample_map_zoom_in.png")
    parser.add_argument("--scale", type=float, default=None)
    parser.add_argument("--duration", type=float, default=40.0)
    parser.add_argument("--fps", type=float, default=2.0)
    parser.add_argument("--min-conf", type=float, default=0.45)
    parser.add_argument("--out", type=Path, default=ROOT / "assets" / "bridge" / "ingame.json")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        raise SystemExit("RapidOCR missing: pip install rapidocr-onnxruntime") from None

    config = AppConfig.load(args.config) if args.config.is_file() else AppConfig()
    calibration = config.calibration
    if calibration is None:
        raise SystemExit("config.json has no calibration (ROI/scale)")
    roi = calibration.roi_px
    scale = args.scale if args.scale is not None else calibration.require_scale()

    matcher = MapMatcher(
        read_image(args.map),
        scale_ratio=scale,
        mask_inner_radius=config.tracking.mask_inner_radius,
        mask_outer_radius=config.tracking.mask_outer_radius,
    )
    engine = RapidOCR()
    backend = PortalBackend()
    backend.start()

    pairs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    last_center: tuple[float, float] | None = None
    period = 1.0 / args.fps if args.fps > 0 else 0.5
    deadline = time.monotonic() + args.duration
    print(f"calibrating for {args.duration:.0f}s — stay in-game, walk around…", flush=True)
    try:
        while time.monotonic() < deadline:
            started = time.monotonic()
            try:
                crop = backend.grab(roi).image
                if last_center is None:
                    result = matcher.global_search(crop)
                else:
                    result = matcher.local_track(crop, last_center, radius=300)
            except (MatchingError, Exception) as exc:  # noqa: BLE001
                print(f"  match error: {exc}", flush=True)
                time.sleep(period)
                continue
            if result.confidence >= args.min_conf:
                last_center = (result.x, result.y)
            coord = read_world(engine, grab_screen())
            if coord is not None and result.confidence >= args.min_conf:
                pairs.append(((result.x, result.y), (coord.x, coord.y)))
                print(
                    f"  pair {len(pairs):2d}: screen=({result.x:.0f},{result.y:.0f}) "
                    f"world=({coord.x:.0f},{coord.y:.0f}) conf={result.confidence:.2f}",
                    flush=True,
                )
            remaining = period - (time.monotonic() - started)
            time.sleep(max(0.0, remaining))
    finally:
        backend.stop()

    print(f"collected {len(pairs)} pairs", flush=True)
    if len(pairs) < 4:
        print("ERROR: need at least 4 valid pairs; try walking more / brighter area", file=sys.stderr)
        return 1
    try:
        bridge = fit_bridge(pairs)
    except BridgeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    save_bridge(bridge, args.out)
    print(
        f"bridge saved -> {args.out} (samples={bridge.samples} rms={bridge.rms:.1f} world units)\n"
        f"matrix={bridge.matrix}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
