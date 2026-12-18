"""Read the in-game ``X,Y,Z`` coordinate readout from a captured UI band.

The overlay uses a tiny, low-contrast font, and general-purpose OCR is
unreliable at the *ends* of the line: the leading minus of ``X`` is frequently
dropped while the internal minuses (``-Y``, ``-Z``) survive. Two crops exploit
that asymmetry:

* a **tight** crop that ends just after the coordinates (before the date/time)
  keeps the leading sign, and
* a **wide** crop that also includes the date reads the magnitudes reliably.

We take the ``X`` sign from the tight crop and the ``X``/``Y`` magnitudes from
the wide crop. Recognition-only mode (``use_det=False``) is used because the
band is already known to contain a single text line; this is both faster and
avoids the detector clipping the leading minus.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import cv2
import numpy as np

from tracker.coordinates import WorldCoordinate

DATE_TIME_RE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}:\d{2}")
NUMBER_RE = re.compile(r"-?\d+")

# WuWa world coordinates stay well inside this range for every mapped region
# (the widest overworld extent is ~15k). Garbage reads such as ``10907222`` or
# a merged ``-6996-733231`` are rejected instead of locking somewhere random.
MAX_ABS_WORLD = 20_000.0

PAD_RATIO = 1.0 / 6.0
MIN_PAD = 4

#: Crop widths as a fraction of the captured frame width, shared with the
#: tracker script: tight ends just after X,Y (keeps the leading minus), wide
#: includes the date/time (reliable magnitudes).
TIGHT_FRACTION = 0.11
WIDE_FRACTION = 0.19


@dataclass(frozen=True)
class BandRead:
    """One OCR pass over the coordinate band."""

    coord: WorldCoordinate | None
    tight_text: str
    wide_text: str
    confidence: float


def _strip_date_time(text: str) -> str:
    return DATE_TIME_RE.split(text, maxsplit=1)[0]


def parse_pair(text: str) -> tuple[int, int] | None:
    """Return the first plausible ``(x, y)`` pair in OCR ``text``.

    The date/time is stripped first so its parts are never mistaken for
    coordinates, and an implausible magnitude (a digit dropped/merged between
    fields) rejects the whole read rather than producing a wrong fix.
    """
    if not text:
        return None
    numbers = NUMBER_RE.findall(_strip_date_time(text))
    if len(numbers) < 2:
        return None
    try:
        x, y = int(numbers[0]), int(numbers[1])
    except ValueError:
        return None
    if abs(x) > MAX_ABS_WORLD or abs(y) > MAX_ABS_WORLD:
        return None
    return x, y


def first_signed(text: str) -> int | None:
    """Return the first signed integer (the ``X`` value/prefix), if any."""
    if not text:
        return None
    numbers = NUMBER_RE.findall(_strip_date_time(text))
    if not numbers:
        return None
    try:
        return int(numbers[0])
    except ValueError:
        return None


class CoordinateReader:
    """OCR a coordinate band using a tight (sign) + wide (magnitude) crop."""

    def __init__(self, engine, tight_px: int, wide_px: int, *, scale: int = 2) -> None:
        if tight_px < 1 or wide_px < 1:
            raise ValueError("crop widths must be positive")
        self._engine = engine
        self._tight_px = int(tight_px)
        self._wide_px = max(int(wide_px), int(tight_px))
        self._scale = max(1, int(scale))

    def warmup(self) -> None:
        """Run one throwaway recognition so the first real frame isn't cold."""
        blank = np.full((50, max(self._tight_px, 64)), 24, dtype=np.uint8)
        self._recognize(cv2.cvtColor(blank, cv2.COLOR_GRAY2BGR))

    def set_frame_size(self, frame_size: tuple[int, int]) -> bool:
        """Rebind the crop widths for a new capture surface size.

        The RapidOCR fallback derives its crops from the frame width; on a
        multi-monitor setup the captured resolution can change. Returns ``True``
        when the crops changed.
        """
        width = int(frame_size[0])
        if width <= 0:
            return False
        tight_px = max(1, int(TIGHT_FRACTION * width))
        wide_px = max(tight_px + 1, int(WIDE_FRACTION * width))
        if tight_px == self._tight_px and wide_px == self._wide_px:
            return False
        self._tight_px = tight_px
        self._wide_px = wide_px
        return True

    def read(
        self, band_bgr: np.ndarray, origin: tuple[int, int] = (0, 0)
    ) -> BandRead:
        # ``origin`` keeps the reader interface uniform with the CTC reader;
        # this reader only needs the band itself.
        del origin
        width = band_bgr.shape[1]
        tight_px = min(self._tight_px, width)
        wide_px = min(self._wide_px, width)

        tight_text = self._recognize(band_bgr[:, :tight_px])
        # A complete tight read already has both magnitudes *and* the correct
        # leading sign, so the slower wide pass is unnecessary. This roughly
        # halves the per-frame OCR cost in the common case.
        tight_pair = parse_pair(tight_text)
        if tight_pair is not None:
            coord = WorldCoordinate(float(tight_pair[0]), float(tight_pair[1]), 0.0)
            return BandRead(coord, tight_text, "", 0.9)

        wide_text = (
            self._recognize(band_bgr[:, :wide_px]) if wide_px > tight_px else ""
        )
        return self.combine(tight_text, wide_text)

    def _recognize(self, crop_bgr: np.ndarray) -> str:
        gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
        gray = cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX)
        pad = max(MIN_PAD, int(round(gray.shape[0] * PAD_RATIO)))
        gray = cv2.copyMakeBorder(
            gray, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=int(np.median(gray))
        )
        gray = cv2.resize(
            gray, None, fx=self._scale, fy=self._scale, interpolation=cv2.INTER_CUBIC
        )
        image = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        try:
            result, _ = self._engine(
                image, use_det=False, use_cls=False, use_rec=True
            )
        except Exception:  # noqa: BLE001 - one bad frame must not stop tracking
            return ""
        if not result:
            return ""
        return " ".join(str(entry[1]) for entry in result)

    @staticmethod
    def combine(tight_text: str, wide_text: str) -> BandRead:
        tight_pair = parse_pair(tight_text)
        wide_pair = parse_pair(wide_text)
        tight_sign = first_signed(tight_text)

        if wide_pair is not None:
            magnitude_x, y = wide_pair
            if tight_sign is not None:
                x = (1 if tight_sign >= 0 else -1) * abs(magnitude_x)
                confidence = 0.9 if tight_pair is None else 0.95
            else:
                x = magnitude_x
                confidence = 0.6
            if (
                tight_pair is not None
                and abs(tight_pair[0]) != abs(magnitude_x)
            ):
                # The tight crop clipped the X value; its sign is still right.
                confidence = 0.85
            coord = WorldCoordinate(float(x), float(y), 0.0)
            return BandRead(coord, tight_text, wide_text, confidence)

        if tight_pair is not None:
            coord = WorldCoordinate(float(tight_pair[0]), float(tight_pair[1]), 0.0)
            return BandRead(coord, tight_text, wide_text, 0.7)

        return BandRead(None, tight_text, wide_text, 0.0)
