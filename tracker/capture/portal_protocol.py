"""Binary protocol shared by the portal backend and its helper process.

The helper runs on a separate interpreter (the system Python that has
``dbus`` and GStreamer GI). Keeping the wire format in a dependency-free
module makes it testable without a graphical session.
"""

from __future__ import annotations

import struct

#: ``width``, ``height``, ``sequence`` for a BGR frame. A width of zero marks
#: an error frame followed by a UTF-8 error line.
HEADER = struct.Struct("<IIQ")
HEADER_SIZE = HEADER.size


def encode_header(width: int, height: int, sequence: int) -> bytes:
    """Pack a frame header."""
    return HEADER.pack(int(width), int(height), int(sequence))


def decode_header(data: bytes) -> tuple[int, int, int]:
    """Unpack a frame header, raising ``ValueError`` for bad lengths."""
    if len(data) != HEADER_SIZE:
        raise ValueError(f"frame header must be {HEADER_SIZE} bytes, got {len(data)}")
    width, height, sequence = HEADER.unpack(data)
    return int(width), int(height), int(sequence)


def crop_bgr(
    data: bytes,
    width: int,
    height: int,
    crop: tuple[int, int, int, int] | None,
) -> tuple[bytes, int, int]:
    """Crop a tightly packed BGR buffer to ``(x, y, w, h)``.

    Returns ``(pixels, width, height)``. The helper uses this instead of
    numpy so it can run on a bare system Python.
    """
    if crop is None:
        return data, width, height
    x, y, crop_width, crop_height = (int(value) for value in crop)
    if (
        x < 0
        or y < 0
        or crop_width <= 0
        or crop_height <= 0
        or x + crop_width > width
        or y + crop_height > height
    ):
        raise ValueError(f"crop {crop} is outside {width}x{height}")
    if len(data) != width * height * 3:
        raise ValueError(f"frame is {len(data)} bytes, expected {width * height * 3}")
    stride = width * 3
    row_bytes = crop_width * 3
    rows = [
        data[row * stride + x * 3 : row * stride + x * 3 + row_bytes]
        for row in range(y, y + crop_height)
    ]
    return b"".join(rows), crop_width, crop_height


#: Default capture rate for the portal helper. The tracker only polls 1-2 Hz,
#: so converting/copying every source frame (60-144 Hz) would burn CPU and RAM
#: bandwidth for nothing. ``videorate drop-only=true`` drops extra frames
#: *before* videoconvert, keeping the busy work proportional to this rate.
DEFAULT_CAPTURE_FPS = 5


def pipeline_description(node_id: int, fd: int, fps: int = DEFAULT_CAPTURE_FPS) -> str:
    """GStreamer pipeline for the portal helper, capped at ``fps`` frames/s."""
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")
    return (
        f"pipewiresrc fd={fd} path={node_id} do-timestamp=true "
        f"! videorate drop-only=true ! video/x-raw,framerate={int(fps)}/1 "
        "! videoconvert ! video/x-raw,format=BGR "
        "! appsink name=sink max-buffers=2 drop=true sync=false"
    )
