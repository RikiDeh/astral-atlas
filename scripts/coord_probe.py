#!/usr/bin/env python3
"""Probe: OCR the in-game world-coordinate overlay and map it to a region.

The coordinate readout (e.g. ``-7194,-879,-224``) is drawn *above* the game
window, so it only shows up in a full-screen capture (``grim``), not in a
single-window grab. This tool grabs the current screen, reads the bottom-left
band with RapidOCR, and reports which region map the position lands on.

Examples:
    python scripts/coord_probe.py                      # capture current screen
    python scripts/coord_probe.py --image shot.png     # test a saved frame
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.coordinates import (  # noqa: E402
    load_overworld_regions,
    parse_coordinate_text,
    resolve_overworld_fix,
)

# Bottom-left band in a 1920x1080 frame; scaled proportionally at other sizes.
BAND = (1035, 1080, 0, 780)


def capture_screen() -> cv2.Mat:
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        path = Path(handle.name)
    try:
        subprocess.run(["grim", str(path)], check=True)
        image = cv2.imread(str(path))
    finally:
        path.unlink(missing_ok=True)
    if image is None:
        raise SystemExit("grim produced no image (is a Hyprland/Wayland session active?)")
    return image


def crop_band(image):
    height, width = image.shape[:2]
    y0, y1, x0, x1 = BAND
    sy = height / 1080.0
    sx = width / 1920.0
    y0, y1 = int(y0 * sy), int(y1 * sy)
    x0, x1 = int(x0 * sx), int(x1 * sx)
    band = image[y0:y1, x0:x1]
    gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
    # The overlay is light-on-dark; CLAHE + invert gives OCR clean dark text.
    gray = cv2.createCLAHE(clipLimit=4.0, tileGridSize=(8, 2)).apply(gray)
    gray = 255 - gray
    band = cv2.resize(gray, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(band, cv2.COLOR_GRAY2BGR)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, default=None, help="Use a saved frame")
    parser.add_argument("--maps", type=Path, default=ROOT / "assets" / "maps")
    args = parser.parse_args(argv)

    if args.image is not None:
        image = cv2.imread(str(args.image))
        if image is None:
            raise SystemExit(f"cannot read {args.image}")
    else:
        image = capture_screen()

    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        raise SystemExit("RapidOCR missing: pip install rapidocr-onnxruntime") from None

    engine = RapidOCR()
    result, _ = engine(crop_band(image))
    text = " ".join(entry[1] for entry in result) if result else ""
    print(f"OCR   : {text!r}")

    coord = parse_coordinate_text(text)
    if coord is None:
        print("coord : (not found)")
        return 1
    print(f"coord : X={coord.x:.0f} Y={coord.y:.0f} Z={coord.z:.0f}")

    fix = resolve_overworld_fix(coord, load_overworld_regions(args.maps))
    if fix is None:
        print("fix   : (outside known overworld regions)")
        return 1
    print(f"fix   : region={fix.region} map_px=({fix.x:.0f}, {fix.y:.0f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
