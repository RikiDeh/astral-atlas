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


#: HUD coordinate band in a 1920x1080 reference frame: the readout lives in the
#: bottom-left corner. Both the helper (pipeline crop) and the tracker (band
#: origin) derive it from this one geometry so they always agree.
BAND_Y = (1030, 1080)
BAND_X1 = 440
REFERENCE_SIZE = (1920, 1080)


def hud_band(frame_size: tuple[int, int]) -> tuple[int, int, int, int]:
    """``(x, y, width, height)`` of the HUD coordinate band for ``frame_size``.

    Ultrawide windows can pillarbox a 16:9 image; the band then has to reach
    the readout right of the black bar. It starts at x=0 and is widened by the
    largest pillarbox offset so one crop covers both layouts.
    """
    width, height = (int(value) for value in frame_size)
    sy = height / REFERENCE_SIZE[1]
    base = max(1, int(BAND_X1 * width / REFERENCE_SIZE[0]))
    from tracker.geometry import pillarbox_offsets

    shift = max(pillarbox_offsets(width, height), default=0)
    return (
        0,
        int(BAND_Y[0] * sy),
        min(width, base + shift),
        max(1, int(round((BAND_Y[1] - BAND_Y[0]) * sy))),
    )


#: Default capture rate for the portal helper. The tracker polls at ~2 Hz, so
#: converting/copying every source frame (60-144 Hz) would burn CPU and RAM
#: bandwidth for nothing. ``videorate drop-only=true`` drops extra frames
#: *before* videocrop/videoconvert, keeping the busy work proportional to this
#: rate.
DEFAULT_CAPTURE_FPS = 2


def crop_filter(
    frame_size: tuple[int, int], crop: tuple[int, int, int, int] | None
) -> str:
    """``videocrop`` caps fragment for ``crop`` = ``(x, y, w, h)``.

    Cropping inside GStreamer means the helper never copies the full window
    frame: only the HUD band (a few dozen KB) crosses the pipe to the tracker.
    """
    if crop is None:
        return ""
    x, y, width, height = (int(value) for value in crop)
    frame_width, frame_height = (int(value) for value in frame_size)
    if (
        x < 0
        or y < 0
        or width <= 0
        or height <= 0
        or x + width > frame_width
        or y + height > frame_height
    ):
        raise ValueError(f"crop {crop} is outside {frame_width}x{frame_height}")
    right = frame_width - (x + width)
    bottom = frame_height - (y + height)
    return f"! videocrop left={x} top={y} right={right} bottom={bottom} "


def pipeline_description(
    node_id: int,
    fd: int,
    fps: int = DEFAULT_CAPTURE_FPS,
    *,
    frame_size: tuple[int, int] | None = None,
    crop: tuple[int, int, int, int] | None = None,
) -> str:
    """GStreamer pipeline for the portal helper, capped at ``fps`` frames/s.

    ``frame_size`` + ``crop`` add a ``videocrop`` right after the rate cap so
    the colour conversion and the pipe only ever carry the HUD band.
    """
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")
    crop_stage = ""
    if crop is not None:
        if frame_size is None:
            raise ValueError("crop needs the frame_size")
        crop_stage = crop_filter(frame_size, crop)
    return (
        f"pipewiresrc fd={fd} path={node_id} do-timestamp=true "
        f"! videorate drop-only=true ! video/x-raw,framerate={int(fps)}/1 "
        f"{crop_stage}"
        "! videoconvert ! video/x-raw,format=BGR "
        "! appsink name=sink max-buffers=1 drop=true sync=false"
    )
