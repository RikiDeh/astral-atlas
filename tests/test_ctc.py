"""Tests for the CTC coordinate reader (model-free parts + optional replay)."""

from __future__ import annotations

import numpy as np
import pytest

from tracker.ctc import (
    BLANK,
    CLASS_COUNT,
    DEFAULT_MODEL,
    MIN_CONFIDENCE,
    CtcReader,
    decode_ctc,
    parse_readout,
    prepare_input,
    readout_box,
)
from tracker.paths import source_root

ROOT = source_root()


def _logits(indices: list[int], steps: int = 24) -> np.ndarray:
    """One-hot logits with blank padding, as the model would emit them."""
    logits = np.zeros((steps, CLASS_COUNT), dtype=np.float32)
    logits[:, BLANK] = 12.0
    for step, index in enumerate(indices):
        logits[step, index] = 24.0
    return logits


def test_decode_collapses_repeats_and_blanks() -> None:
    # classes: '0'=1, '1'=2, '2'=3, '3'=4, '-'=11, ','=12
    text, conf = decode_ctc(_logits([1, 1, BLANK, 2, 3, 12, 11, 4]))
    assert text == "012,-3"
    assert conf > 0.99


def test_decode_blank_only() -> None:
    assert decode_ctc(_logits([])) == ("", 0.0)


def test_decode_rejects_wrong_shape() -> None:
    assert decode_ctc(np.zeros((4, 3), dtype=np.float32)) == ("", 0.0)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("-6996,-733,-231", (-6996, -733)),
        ("-6828,-822,222", (-6828, -822)),
        ("-6996,-733", (-6996, -733)),
        ("0,0,0", (0, 0)),
    ],
)
def test_parse_readout_accepts_coordinates(text, expected) -> None:
    assert parse_readout(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "10907222",
        "-6996-733-231",  # commas lost: fields merged, must not guess
        "-6996,-733231",  # Y merged with Z
        "99999,1",  # out of world bounds
        "-6996,-733,-231,-4",
        "-6996,abc",
        ",-,-",
    ],
)
def test_parse_readout_rejects_garbage(text) -> None:
    assert parse_readout(text) is None


def test_readout_box_is_bottom_anchored() -> None:
    assert readout_box((1920, 1080)) == (1054, 24, 240)
    assert readout_box((1600, 900)) == (878, 20, 200)
    # 16:10 and QHD: the HUD scales by min(width/1600, height/900).
    assert readout_box((1920, 1200)) == (1174, 24, 240)
    assert readout_box((2560, 1440)) == (1405, 32, 320)
    assert readout_box((0, 0)) is None


def test_prepare_input_pads_and_resizes() -> None:
    crop = np.full((20, 100, 3), 40, dtype=np.uint8)
    out = prepare_input(crop)
    assert out.shape == (32, 320, 3)

    exact = np.full((20, 200, 3), 40, dtype=np.uint8)
    assert prepare_input(exact).shape == (32, 320, 3)


@pytest.mark.skipif(not DEFAULT_MODEL.is_file(), reason="CTC model not fetched")
def test_read_sample_screenshot() -> None:
    """End-to-end replay of the real 1080p frame; needs the fetched model."""
    pytest.importorskip("onnxruntime")
    cv2 = pytest.importorskip("cv2")
    sample = ROOT / "assets" / "sample_screen.png"
    image = cv2.imread(str(sample))
    if image is None:
        pytest.skip("sample screenshot missing")

    height, width = image.shape[:2]
    y0 = int(1030 * height / 1080)
    band = image[y0:, : int(440 * width / 1920)]
    reader = CtcReader(DEFAULT_MODEL, (width, height))
    reader.warmup()
    result = reader.read(band, (0, y0))

    assert result.coord is not None
    assert (result.coord.x, result.coord.y) == (-6996.0, -733.0)
    assert result.confidence >= MIN_CONFIDENCE


def test_read_stops_early_once_two_crops_agree() -> None:
    """The vote scan must not pay for every shift when the read is already solid."""
    if not DEFAULT_MODEL.is_file():
        pytest.skip("CTC model not downloaded")
    cv2 = pytest.importorskip("cv2")

    frame = ROOT / "assets" / "sample_screen.png"
    if not frame.is_file():
        pytest.skip("sample frame not available")
    image = cv2.imread(str(frame))
    assert image is not None
    height, width = image.shape[:2]
    y0 = int(1030 * height / 1080)
    band = image[y0:, : int(440 * width / 1920)]

    reader = CtcReader(DEFAULT_MODEL, (width, height))
    reader.warmup()
    runs = {"count": 0}
    original = reader._run

    def counted(prepared):
        runs["count"] += 1
        return original(prepared)

    reader._run = counted
    read = reader.read(band, (0, y0))
    assert read.coord is not None
    assert (round(read.coord.x), round(read.coord.y)) == (-6996, -733)
    # The full scan is 7 offsets x 4 channel variants = 28 crops; a clear read
    # settles after the first two agreeing crops.
    assert runs["count"] <= 8


def test_read_finds_readout_when_box_is_shifted() -> None:
    """The nominal box can be a few pixels off; nearby offsets are scanned."""
    if not DEFAULT_MODEL.is_file():
        pytest.skip("CTC model not downloaded")
    import cv2

    frame = ROOT / "assets" / "sample_screen.png"
    if not frame.is_file():
        pytest.skip("sample frame not available")
    image = cv2.imread(str(frame))
    assert image is not None
    # Pad the band so the readout sits lower than the nominal box expects.
    pad = 8
    band = cv2.copyMakeBorder(
        image[1000:1080, 0:440], pad, 0, 0, 0, cv2.BORDER_REPLICATE
    )
    reader = CtcReader(DEFAULT_MODEL, (1920, 1080))
    read = reader.read(band, (0, 1000 - pad))
    assert read.coord is not None
    assert (round(read.coord.x), round(read.coord.y)) == (-6996, -733)


def test_parse_triple_keeps_z_and_defaults_it() -> None:
    from tracker.ctc import parse_triple

    assert parse_triple("-426,-5809,371") == (-426, -5809, 371)
    assert parse_triple("-261,15") == (-261, 15, 0)
    assert parse_triple("61,15,-58") == (61, 15, -58)
    assert parse_triple("-426,--5809") is None
    assert parse_triple("999999,1,2") is None


def test_read_keeps_the_x_sign_across_channels() -> None:
    """The grey channel can drop the leading minus; min(R,G,B) keeps it."""
    if not DEFAULT_MODEL.is_file():
        pytest.skip("CTC model not downloaded")
    import cv2

    frame = ROOT / "assets" / "sample_screen.png"
    if not frame.is_file():
        pytest.skip("sample frame not available")
    image = cv2.imread(str(frame))
    reader = CtcReader(DEFAULT_MODEL, (1920, 1080))
    read = reader.read(image[1000:1080, 0:440], (0, 1000))
    assert read.coord is not None
    assert read.coord.x == -6996
    assert read.coord.y == -733
    assert read.coord.z == -231


def test_set_frame_size_rebinds_the_readout_box() -> None:
    """A monitor change alters the box; the reader must follow it."""
    if not DEFAULT_MODEL.is_file():
        pytest.skip("CTC model not downloaded")
    reader = CtcReader(DEFAULT_MODEL, (1920, 1080))
    assert reader._box == readout_box((1920, 1080))
    assert reader.set_frame_size((2560, 1440)) is True
    assert reader._box == readout_box((2560, 1440))
    assert reader.set_frame_size((2560, 1440)) is False
