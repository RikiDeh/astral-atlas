from __future__ import annotations

import numpy as np
import pytest

from tracker.capture import (
    BACKEND_NAMES,
    CaptureError,
    CaptureFrame,
    available_backends,
    create_backend,
    detect_backend_name,
)
from tracker.capture.base import CaptureBackend
from tracker.capture.grim_backend import GrimBackend
from tracker.capture.mss_backend import MssBackend
from tracker.geometry import GeometryError, Region, Size


class FakeBackend(CaptureBackend):
    name = "fake"
    supports_region = True

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[Region | None] = []

    @classmethod
    def is_available(cls) -> bool:
        return True

    def grab(self, region: Region | None = None) -> CaptureFrame:
        self._ensure_started()
        self.calls.append(region)
        height = region.height if region else 10
        width = region.width if region else 20
        image = np.zeros((height, width, 3), dtype=np.uint8)
        return CaptureFrame(image=image, timestamp=0.0, region=region)

    def screen_size(self) -> Size:
        return Size(1920, 1080)


def test_fake_backend_context_manager_and_region_validation() -> None:
    backend = FakeBackend()
    assert not backend._started
    with backend as running:
        assert running._started
        frame = running.grab(Region(10, 20, 30, 40))
        assert frame.size == Size(30, 40)
        assert frame.region == Region(10, 20, 30, 40)

        with pytest.raises(GeometryError):
            running.validate_region(Region(1900, 1000, 100, 100))
    assert not backend._started
    assert backend.calls == [Region(10, 20, 30, 40)]


def test_capture_frame_validation() -> None:
    good = np.zeros((10, 20, 3), dtype=np.uint8)
    assert CaptureFrame(good, 0.0).size == Size(20, 10)

    with pytest.raises(CaptureError, match="HxWx3"):
        CaptureFrame(np.zeros((10, 20), dtype=np.uint8), 0.0)
    with pytest.raises(CaptureError, match="uint8"):
        CaptureFrame(np.zeros((10, 20, 3), dtype=np.float32), 0.0)
    with pytest.raises(CaptureError, match="numpy array"):
        CaptureFrame("image", 0.0)  # type: ignore[arg-type]


def test_registry_exposes_all_backends() -> None:
    availability = available_backends()
    assert set(availability) == set(BACKEND_NAMES)
    assert all(isinstance(value, bool) for value in availability.values())


def test_backend_env_override(monkeypatch) -> None:
    monkeypatch.setenv("WUWA_CAPTURE_BACKEND", "mss")
    assert detect_backend_name() == "mss"
    monkeypatch.setenv("WUWA_CAPTURE_BACKEND", "auto")
    assert detect_backend_name() in BACKEND_NAMES


def test_create_backend_unknown_name() -> None:
    with pytest.raises(CaptureError, match="unknown capture backend"):
        create_backend("magic")


def test_create_backend_unavailable_has_hint() -> None:
    with pytest.raises(CaptureError, match="bettercam|Windows"):
        create_backend("bettercam")


def test_grim_command_builder() -> None:
    backend = GrimBackend(output="eDP-1")
    backend._output = "eDP-1"
    backend._origin = (0, 0)
    region = Region(10, 20, 300, 200)
    # -o and -g are mutually exclusive: regions use layout coordinates.
    assert backend._build_command(region) == [
        backend._binary,
        "-t",
        "ppm",
        "-g",
        "10,20 300x200",
        "-",
    ]
    backend._origin = (1920, 0)
    assert backend._build_command(region)[-3] == "-g"
    assert backend._build_command(region)[-2] == "1930,20 300x200"
    assert backend._build_command(None) == [
        backend._binary,
        "-t",
        "ppm",
        "-o",
        "eDP-1",
        "-",
    ]
    assert "grim" in backend._binary


def test_mss_note_mentions_platform() -> None:
    assert isinstance(MssBackend.platform_note(), str)
    assert MssBackend.platform_note()


def test_grim_select_output_retargets_monitor() -> None:
    backend = GrimBackend()
    monitors = [
        {"name": "eDP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "focused": True},
        {"name": "HDMI-A-1", "x": 1920, "y": 0, "width": 2560, "height": 1440, "focused": False},
    ]
    backend._hyprland_monitors = lambda: monitors  # type: ignore[method-assign]
    backend._output = "eDP-1"
    backend._origin = (0, 0)
    backend._screen_size = Size(1920, 1080)

    # Moving to the other monitor reports a change and updates origin/size.
    assert backend.select_output("HDMI-A-1") is True
    assert backend.output == "HDMI-A-1"
    assert backend._origin == (1920, 0)
    assert backend.screen_size() == Size(2560, 1440)
    # Selecting the same monitor again is a no-op.
    assert backend.select_output("HDMI-A-1") is False


def test_grim_select_output_falls_back_to_focused() -> None:
    backend = GrimBackend()
    monitors = [
        {"name": "eDP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "focused": False},
        {"name": "HDMI-A-1", "x": 1920, "y": 0, "width": 2560, "height": 1440, "focused": True},
    ]
    backend._hyprland_monitors = lambda: monitors  # type: ignore[method-assign]
    backend._output = None
    backend._origin = (0, 0)
    assert backend.select_output(None) is True
    assert backend.output == "HDMI-A-1"
    assert backend._origin == (1920, 0)
