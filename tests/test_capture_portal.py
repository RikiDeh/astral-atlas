from __future__ import annotations

from pathlib import Path

import pytest

from tracker.capture.portal_backend import PortalBackend, default_token_file
from tracker.capture.portal_protocol import (
    DEFAULT_CAPTURE_FPS,
    HEADER_SIZE,
    crop_bgr,
    decode_header,
    encode_header,
    pipeline_description,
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


def test_portal_pipeline_caps_capture_rate() -> None:
    """The pipeline must throttle before videoconvert, not convert every frame."""
    desc = pipeline_description(12, 34)
    assert f"framerate={DEFAULT_CAPTURE_FPS}/1" in desc
    assert "videorate drop-only=true" in desc
    # videorate sits between the source and the (expensive) colour conversion.
    assert desc.index("pipewiresrc") < desc.index("videorate") < desc.index("videoconvert")
    assert "format=BGR" in desc
    assert "drop=true" in desc


def test_portal_pipeline_fps_is_configurable() -> None:
    desc = pipeline_description(1, 2, fps=3)
    assert "framerate=3/1" in desc
    with pytest.raises(ValueError, match="fps"):
        pipeline_description(1, 2, fps=0)


def test_portal_pipeline_crops_the_hud_band() -> None:
    """videocrop must sit before videoconvert so only the band is converted."""
    desc = pipeline_description(
        1, 2, frame_size=(2560, 1440), crop=(0, 1373, 586, 67)
    )
    assert "videocrop left=0 top=1373 right=1974 bottom=0" in desc
    assert desc.index("videorate") < desc.index("videocrop") < desc.index("videoconvert")
    # max-buffers=1 keeps only the newest band frame in flight.
    assert "max-buffers=1" in desc


def test_portal_pipeline_rejects_bad_crop() -> None:
    with pytest.raises(ValueError, match="outside"):
        pipeline_description(1, 2, frame_size=(100, 100), crop=(50, 50, 100, 10))
    with pytest.raises(ValueError, match="frame_size"):
        pipeline_description(1, 2, crop=(0, 0, 10, 10))


def test_hud_band_matches_the_tracker_geometry() -> None:
    from tracker.capture.portal_protocol import hud_band

    # 1920x1080 reference: bottom-left strip the tracker reads.
    assert hud_band((1920, 1080)) == (0, 1030, 440, 50)
    x, y, width, height = hud_band((2560, 1440))
    assert (x, y) == (0, 1373)
    assert y + height <= 1440
    assert width == int(440 * 2560 / 1920)
    # Ultrawide widens the band to cover a pillarboxed 16:9 readout.
    x, y, width, height = hud_band((3440, 1440))
    assert x == 0
    assert width == int(440 * 3440 / 1920) + 760
    assert x + width <= 3440


def test_portal_backend_availability_is_boolean() -> None:
    assert isinstance(PortalBackend.is_available(), bool)


def test_portal_backend_accepts_cli_output_option(tmp_path) -> None:
    backend = PortalBackend(output="eDP-1", token_file=tmp_path / "token.json")
    assert backend.requested_output == "eDP-1"
    assert backend.token_file == Path(tmp_path / "token.json")
