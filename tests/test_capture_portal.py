from __future__ import annotations

from pathlib import Path

import pytest

from tracker.capture.portal_backend import PortalBackend, default_token_file
from tracker.capture.portal_protocol import (
    HEADER_SIZE,
    crop_bgr,
    decode_header,
    encode_header,
)


def test_portal_header_roundtrip() -> None:
    header = encode_header(1920, 1080, 42)
    assert len(header) == HEADER_SIZE
    assert decode_header(header) == (1920, 1080, 42)


def test_portal_header_requires_full_struct() -> None:
    with pytest.raises(ValueError, match="header"):
        decode_header(b"\x00\x01")


def test_crop_bgr_crops_rows_and_columns() -> None:
    # 4x3 BGR image: one distinct byte per pixel channel.
    pixels = bytearray()
    for y in range(3):
        for x in range(4):
            pixels.extend((x, y, x + y))
    cropped, width, height = crop_bgr(bytes(pixels), 4, 3, (1, 1, 2, 2))
    assert (width, height) == (2, 2)
    assert cropped == bytes(
        [
            1, 1, 2, 2, 1, 3,
            1, 2, 3, 2, 2, 4,
        ]
    )


def test_crop_bgr_passthrough_without_crop() -> None:
    data = bytes(range(4 * 3 * 3))
    assert crop_bgr(data, 4, 3, None) == (data, 4, 3)


@pytest.mark.parametrize(
    "crop",
    [(0, 0, 5, 2), (-1, 0, 2, 2), (0, 0, 0, 2), (3, 2, 2, 2)],
)
def test_crop_bgr_rejects_out_of_bounds(crop) -> None:
    with pytest.raises(ValueError, match="outside"):
        crop_bgr(b"\x00" * (4 * 3 * 3), 4, 3, crop)


def test_default_token_file_honours_xdg(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert default_token_file() == tmp_path / "wuwa-live-map" / "portal.json"


def test_portal_backend_availability_is_boolean() -> None:
    assert isinstance(PortalBackend.is_available(), bool)


def test_portal_backend_accepts_cli_output_option(tmp_path) -> None:
    backend = PortalBackend(output="eDP-1", token_file=tmp_path / "token.json")
    assert backend.requested_output == "eDP-1"
    assert backend.token_file == Path(tmp_path / "token.json")
