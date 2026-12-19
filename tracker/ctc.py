"""Read the coordinate readout with IMAO's tiny CTC model.

The model is a 32x320, 13-class CTC recognizer (blank, ``0``-``9``, ``-``,
``,``) trained on this exact HUD. It is about 1 MB and runs in ~1 ms per frame
on CPU, so it replaces the general-purpose OCR as the primary reader while
staying usable on low-spec machines.

Preprocessing mirrors upstream's ``PrepareCtcRoi``: take the left 10:1 strip,
resize to 320x32, feed RGB in ``[0, 1]``. The readout hugs the bottom-left
edge, so the crop is derived from the frame size (HudLayout reference 1600x900)
rather than hardcoded pixels.

Two channels are tried because the HUD text is neutral grey while most game
backdrops are warm: the luminance channel is upstream-native, and
``min(R, G, B)`` keeps the text bright on saturated backgrounds. The LAB-CLAHE
sharpening pass is the same last-resort fallback upstream uses.

Model source (GPL-3.0, not redistributed here):
https://github.com/kahvia-d/IMAO/tree/main/Assets/models/coordinate-ctc
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import cv2
import numpy as np

from tracker.coordinates import WorldCoordinate
from tracker.ocr import BandRead
from tracker.paths import data_path

DEFAULT_MODEL = data_path("assets", "models", "coord_ctc_v1.onnx")
MODEL_ENV = "WUWA_CTC_MODEL"

# HudLayout.h reference client: the readout hugs the bottom edge and starts at
# reference x=20. We keep a little left margin (x=0) because the leading minus
# is easy to clip; the 10:1 crop then ends before the date/time watermark.
REFERENCE_WIDTH = 1600.0
REFERENCE_HEIGHT = 900.0
READOUT_TOP = 878.0
READOUT_HEIGHT = 20.0

INPUT_HEIGHT = 32
INPUT_WIDTH = 320
CHARSET = "0123456789-,"
BLANK = 0
CLASS_COUNT = len(CHARSET) + 1

# Upstream gate: 0.78 keeps false reads near zero on native 1080p captures.
# Below it a strict parse is still returned (the 2-frame gate debounces it).
MIN_CONFIDENCE = 0.78
MIN_FALLBACK_CONFIDENCE = 0.50
MAX_ABS_WORLD = 20_000

_INT_RE = re.compile(r"-?\d{1,6}")


def resolve_model_path(explicit: str | Path | None = None) -> Path:
    """Return the configured model path (``--ctc-model`` → env → default)."""
    raw = explicit or os.environ.get(MODEL_ENV) or DEFAULT_MODEL
    return Path(raw).expanduser()


def readout_box(
    frame_size: tuple[int, int],
) -> tuple[int, int, int, int] | None:
    """Return ``(top, height, width)`` of the readout in full-frame pixels.

    The strip is bottom-anchored, so this works at any resolution / aspect
    ratio. The width is the left 10:1 area the model consumes; the caller pads
    it if the capture is narrower.
    """
    width, height = frame_size
    if width <= 0 or height <= 0:
        return None
    scale = min(width / REFERENCE_WIDTH, height / REFERENCE_HEIGHT)
    top = int(round(height - (REFERENCE_HEIGHT - READOUT_TOP) * scale))
    strip = max(8, int(round(READOUT_HEIGHT * scale)))
    return top, strip, max(16, strip * 10)


REFERENCE_ASPECT = REFERENCE_WIDTH / REFERENCE_HEIGHT


def _readout_offsets(frame_size: tuple[int, int]) -> tuple[int, ...]:
    """Horizontal offsets to scan: x=0 first, then pillarbox positions."""
    from tracker.geometry import pillarbox_offsets

    return pillarbox_offsets(frame_size[0], frame_size[1])


def prepare_input(crop: np.ndarray, *, interp: int = cv2.INTER_LINEAR) -> np.ndarray:
    """Mirror upstream ``PrepareCtcRoi``: left 10:1 strip → 320x32 BGR."""
    if crop.ndim == 2:
        bgr = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
    elif crop.shape[2] == 4:
        bgr = cv2.cvtColor(crop, cv2.COLOR_BGRA2BGR)
    else:
        bgr = crop
    target_w = max(16, int(round(bgr.shape[0] * 10.0)))
    if bgr.shape[1] >= target_w:
        roi = bgr[:, :target_w]
    else:
        roi = cv2.copyMakeBorder(
            bgr, 0, 0, 0, target_w - bgr.shape[1], cv2.BORDER_REPLICATE
        )
    return cv2.resize(roi, (INPUT_WIDTH, INPUT_HEIGHT), interpolation=interp)


def enhance_lab(bgr: np.ndarray) -> np.ndarray:
    """Upstream's fallback: LAB-CLAHE plus a light unsharp pass."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2Lab)
    channels = list(cv2.split(lab))
    channels[0] = cv2.createCLAHE(2.5, (6, 4)).apply(channels[0])
    channels[0] = cv2.addWeighted(
        channels[0],
        1.35,
        cv2.GaussianBlur(channels[0], (0, 0), 0.9),
        -0.35,
        0.0,
    )
    return cv2.cvtColor(cv2.merge(channels), cv2.COLOR_Lab2BGR)


def channel_view(crop: np.ndarray, name: str) -> np.ndarray:
    """Return a 3-channel view of the luminance or ``min(R, G, B)`` plane."""
    if crop.ndim == 2:
        bgr = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
    elif crop.shape[2] == 4:
        bgr = cv2.cvtColor(crop, cv2.COLOR_BGRA2BGR)
    else:
        bgr = crop
    # ``min`` is the darkest of the three planes: it suppresses warm/coloured
    # backgrounds while leaving the neutral HUD text bright.
    plane = (
        bgr.min(axis=2)
        if name == "min"
        else cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    )
    return cv2.cvtColor(plane, cv2.COLOR_GRAY2BGR)


def decode_ctc(logits: np.ndarray) -> tuple[str, float]:
    """Greedy CTC decode; returns ``(text, min_character_probability)``."""
    if logits.ndim != 2 or logits.shape[1] != CLASS_COUNT:
        return "", 0.0
    previous = BLANK
    current = 0.0
    minimum = 1.0
    chars: list[str] = []
    for row in logits:
        shifted = row - row.max()
        total = float(np.exp(shifted).sum())
        index = int(row.argmax())
        prob = 1.0 / total if total > 0 else 0.0
        if index != BLANK:
            if index != previous:
                if previous != BLANK:
                    minimum = min(minimum, current)
                chars.append(CHARSET[index - 1])
                current = prob
            else:
                current = max(current, prob)
        elif previous != BLANK:
            minimum = min(minimum, current)
            current = 0.0
        previous = index
    if previous != BLANK:
        minimum = min(minimum, current)
    return "".join(chars), (minimum if chars else 0.0)


def parse_readout(text: str) -> tuple[int, int] | None:
    """Strictly parse ``X,Y[,Z]`` from a CTC read.

    Rejecting anything that is not exactly 2-3 comma-separated integers is what
    makes the reader safe: a merged ``-6996-733231`` or a fragment never turns
    into a plausible-looking fix.
    """
    parts = [part for part in text.strip().split(",") if part]
    if len(parts) not in (2, 3):
        return None
    if not all(_INT_RE.fullmatch(part) for part in parts):
        return None
    x, y = int(parts[0]), int(parts[1])
    if abs(x) > MAX_ABS_WORLD or abs(y) > MAX_ABS_WORLD:
        return None
    return x, y


def parse_triple(text: str) -> tuple[int, int, int] | None:
    """Like :func:`parse_readout` but always returns ``(x, y, z)``.

    ``z`` is ``0`` when the model only emitted two fields; the HUD's altitude
    is not used for map placement anyway.
    """
    parts = [part for part in text.strip().split(",") if part]
    if len(parts) not in (2, 3):
        return None
    if not all(_INT_RE.fullmatch(part) for part in parts):
        return None
    x, y = int(parts[0]), int(parts[1])
    z = int(parts[2]) if len(parts) == 3 else 0
    if abs(x) > MAX_ABS_WORLD or abs(y) > MAX_ABS_WORLD:
        return None
    return x, y, z


class CtcReader:
    """Coordinate reader backed by IMAO's CTC model (single-line, ~1 ms)."""

    name = "ctc"

    def __init__(
        self,
        model_path: str | Path = DEFAULT_MODEL,
        frame_size: tuple[int, int] = (1920, 1080),
    ) -> None:
        path = Path(model_path)
        if not path.is_file():
            raise FileNotFoundError(
                f"CTC model not found: {path}\n"
                "Run: python scripts/fetch_ctc_model.py"
            )
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError(
                "onnxruntime is required for the CTC reader: pip install onnxruntime"
            ) from exc

        options = ort.SessionOptions()
        # A 1 MB model at 2 fps does not benefit from a thread pool, and one
        # thread keeps the tracker friendly to low-spec machines.
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self._session = ort.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self._input = self._session.get_inputs()[0].name
        self._frame_size = (int(frame_size[0]), int(frame_size[1]))
        self._box = readout_box(self._frame_size)
        #: Horizontal offset of the last successful read (pillarboxed ultrawide).
        self.readout_x = 0
        self._blank = np.zeros((1, 3, INPUT_HEIGHT, INPUT_WIDTH), dtype=np.float32)

    def warmup(self) -> None:
        self._session.run(None, {self._input: self._blank})

    def set_frame_size(self, frame_size: tuple[int, int]) -> bool:
        """Rebind the readout box for a new capture surface size.

        Multi-monitor setups can capture a different resolution when the game
        moves to another monitor; the box is derived from the frame size, so it
        must follow. Returns ``True`` when the box changed.
        """
        size = (int(frame_size[0]), int(frame_size[1]))
        if size == self._frame_size:
            return False
        self._frame_size = size
        self._box = readout_box(size)
        self.readout_x = 0
        return True

    def _run(self, bgr: np.ndarray) -> np.ndarray:
        tensor = np.empty((1, 3, INPUT_HEIGHT, INPUT_WIDTH), dtype=np.float32)
        tensor[0, 0] = bgr[:, :, 2] * (1.0 / 255.0)
        tensor[0, 1] = bgr[:, :, 1] * (1.0 / 255.0)
        tensor[0, 2] = bgr[:, :, 0] * (1.0 / 255.0)
        return self._session.run(None, {self._input: tensor})[0][0]

    def _scan_at(
        self,
        band_bgr: np.ndarray,
        x0: int,
        y0: int,
        strip: int,
        crop_w: int,
    ) -> tuple[list[tuple[tuple[int, int, int], float]], str, float]:
        """OCR one horizontal position across the small vertical shift window."""
        votes: list[tuple[tuple[int, int, int], float]] = []
        last_text, last_prob = "", 0.0
        agreed = False
        for shift in (0, -2, 2, -4, 4, -6, 6):
            y = y0 + shift
            if y < 0 or y + strip > band_bgr.shape[0]:
                continue
            crop = band_bgr[y : y + strip, x0 : x0 + crop_w]
            # ``min(R,G,B)`` goes first: it keeps the neutral HUD text and the
            # leading minus on warm backdrops, so the common case settles after
            # two crops instead of scanning every shift and channel.
            for channel, enhanced in (
                ("min", False),
                ("min", True),
                ("gray", False),
                ("gray", True),
            ):
                prepared = prepare_input(
                    channel_view(crop, channel),
                    interp=cv2.INTER_CUBIC if enhanced else cv2.INTER_LINEAR,
                )
                if enhanced:
                    prepared = enhance_lab(prepared)
                text, prob = decode_ctc(self._run(prepared))
                last_text, last_prob = text, prob
                if prob < MIN_FALLBACK_CONFIDENCE:
                    continue
                triple = parse_triple(text)
                if triple is None:
                    continue
                votes.append((triple, float(prob)))
                # Two crops agreeing at the upstream confidence bar is the same
                # evidence the full scan would weigh, at a tenth of the cost.
                if sum(
                    1
                    for item, item_prob in votes
                    if item == triple and item_prob >= MIN_CONFIDENCE
                ) >= 2:
                    agreed = True
                    break
            if agreed:
                break
        return votes, last_text, last_prob

    def _vote_fields(
        self, votes: list[tuple[tuple[int, int, int], float]]
    ) -> tuple[tuple[int, int, int], float]:
        """Majority vote per field weighted by confidence; returns (triple, conf)."""

        def field_vote(index: int) -> tuple[int, float]:
            weights: dict[int, float] = {}
            for triple, prob in votes:
                weights[triple[index]] = weights.get(triple[index], 0.0) + prob
            value, weight = max(weights.items(), key=lambda item: item[1])
            return value, weight

        x, xw = field_vote(0)
        y, yw = field_vote(1)
        z, _ = field_vote(2)
        total = sum(prob for _, prob in votes)
        confidence = min(1.0, (xw + yw) / (2.0 * total / 3.0)) if total else 0.0
        return (x, y, z), confidence

    def read(
        self, band_bgr: np.ndarray, origin: tuple[int, int] = (0, 0)
    ) -> BandRead:
        if self._box is None:
            return BandRead(None, "", "", 0.0)
        top, strip, crop_w = self._box
        y0 = top - origin[1]
        x0 = -origin[0]
        if y0 < 0 or x0 < 0 or y0 + strip > band_bgr.shape[0]:
            return BandRead(None, "", "", 0.0)

        # The nominal box comes from a reference layout; the game's UI scale
        # and the chat line above the readout can shift the text by a few
        # pixels. Scan a small vertical window and vote per field: each crop
        # yields X, Y and Z, and the most common value per field wins, weighted
        # by confidence. The leading minus of X is the fragile part (a grey
        # channel often drops it while min(R,G,B) keeps it), so combining many
        # crops is far safer than trusting a single best-looking read.
        #
        # Ultrawide screens may pillarbox a 16:9/16:10 image; the readout then
        # sits right of the black bar. x=0 is always tried first and settles
        # the common case; the pillarbox offsets are only scanned when x=0 is
        # missing or weak, and the most confident position wins.
        positions = (0, *_readout_offsets(self._frame_size))
        # Candidate: (offset, triple, confidence, votes, canonical_text).
        # Overlapping pillarbox offsets produce suffix crops of the same line
        # ("723,-231,0" instead of "-6996,-723,-231") that also read with high
        # confidence, so the longest complete readout wins, then confidence,
        # then the number of agreeing votes.
        best: tuple[int, tuple[int, int, int], float, int, str] | None = None
        last_text, last_prob = "", 0.0
        for offset in positions:
            if x0 + offset + crop_w > band_bgr.shape[1]:
                continue
            votes, text, prob = self._scan_at(
                band_bgr, x0 + offset, y0, strip, crop_w
            )
            last_text, last_prob = text, prob
            if not votes:
                continue
            triple, confidence = self._vote_fields(votes)
            canonical = f"{triple[0]},{triple[1]},{triple[2]}"
            candidate = (offset, triple, confidence, len(votes), canonical)
            if best is None or (len(canonical), confidence, len(votes)) > (
                len(best[4]),
                best[2],
                best[3],
            ):
                best = candidate
            # Native layout (offset 0) at the upstream bar: no need to scan
            # the pillarbox positions, keeping the 1080p path at ~1 ms.
            if offset == 0 and confidence >= MIN_CONFIDENCE:
                break

        if best is None:
            return BandRead(None, last_text, "", last_prob)
        readout_x, (x, y, z), confidence, _votes, text = best
        self.readout_x = readout_x
        if confidence < MIN_FALLBACK_CONFIDENCE:
            return BandRead(None, text, "", confidence)
        return BandRead(
            WorldCoordinate(float(x), float(y), float(z)), text, "", confidence
        )
