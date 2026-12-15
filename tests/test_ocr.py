"""Tests for the coordinate-band OCR reader (no model required)."""

from __future__ import annotations

import numpy as np

from tracker.ocr import CoordinateReader, first_signed, parse_pair


class _StubEngine:
    """Fake RapidOCR that returns scripted texts and counts calls."""

    def __init__(self, texts: list[str]) -> None:
        self._texts = texts
        self.calls = 0

    def __call__(self, image, **kwargs):  # noqa: ANN001, ANN003
        text = self._texts[min(self.calls, len(self._texts) - 1)]
        self.calls += 1
        box = [[0, 0], [1, 0], [1, 1], [0, 1]]
        return [[box, text, 0.9]], None


def test_read_skips_wide_pass_when_tight_is_complete() -> None:
    engine = _StubEngine(["-6847,-832,-221"])
    reader = CoordinateReader(engine, tight_px=20, wide_px=40)
    band = np.zeros((10, 60, 3), dtype=np.uint8)
    read = reader.read(band)
    assert read.coord is not None
    assert (read.coord.x, read.coord.y) == (-6847.0, -832.0)
    assert engine.calls == 1


def test_read_uses_wide_pass_when_tight_is_partial() -> None:
    engine = _StubEngine(["-6847", "-6847,-832"])
    reader = CoordinateReader(engine, tight_px=20, wide_px=40)
    band = np.zeros((10, 60, 3), dtype=np.uint8)
    read = reader.read(band)
    assert read.coord is not None
    assert (read.coord.x, read.coord.y) == (-6847.0, -832.0)
    assert engine.calls == 2


def test_parse_comma_form() -> None:
    assert parse_pair("-7194,-879,-224 2026-12-15 09:52:52+7 HD") == (-7194, -879)


def test_parse_without_commas() -> None:
    assert parse_pair("-7194-879-224 2026-12-1 09:52") == (-7194, -879)


def test_parse_dot_as_comma() -> None:
    # OCR often renders the comma as a dot; the time pattern must not split it.
    assert parse_pair("-6996.-733") == (-6996, -733)


def test_parse_rejects_date_only() -> None:
    assert parse_pair("2026-12-15 20:55:25+7") is None


def test_parse_rejects_merged_digits() -> None:
    # The Z minus was dropped, merging Y and Z into one implausible number.
    assert parse_pair("-6996-733231") is None


def test_parse_rejects_single_number() -> None:
    assert parse_pair("10907222") is None


def test_parse_rejects_huge_magnitude() -> None:
    assert parse_pair("30000,-733") is None


def test_first_signed_keeps_leading_minus() -> None:
    assert first_signed("-6996-733 F231") == -6996


def test_first_signed_ignores_date() -> None:
    assert first_signed("2026-12-14 20:55:25+7") is None


def test_combine_prefers_tight_sign() -> None:
    read = CoordinateReader.combine("-6996-733", "6996-733 2026-12-14 231 20.5")
    assert read.coord is not None
    assert (read.coord.x, read.coord.y) == (-6996.0, -733.0)
    assert read.confidence >= 0.9


def test_combine_recovers_from_truncated_tight_crop() -> None:
    # The tight crop clipped the X value but still saw its sign.
    read = CoordinateReader.combine("-699", "6996-733")
    assert read.coord is not None
    assert (read.coord.x, read.coord.y) == (-6996.0, -733.0)


def test_combine_falls_back_to_tight_pair() -> None:
    read = CoordinateReader.combine("-6996-733 231", "")
    assert read.coord is not None
    assert (read.coord.x, read.coord.y) == (-6996.0, -733.0)


def test_combine_falls_back_to_wide_without_sign() -> None:
    read = CoordinateReader.combine("", "6996-733")
    assert read.coord is not None
    assert (read.coord.x, read.coord.y) == (6996.0, -733.0)


def test_combine_empty_is_none() -> None:
    read = CoordinateReader.combine("", "")
    assert read.coord is None
    assert read.confidence == 0.0
