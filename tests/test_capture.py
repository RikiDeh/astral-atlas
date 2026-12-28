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


def _fake_mss_monitors() -> list[dict[str, object]]:
    # mss index 0 is the virtual "all monitors" rectangle.
    return [
        {"left": 0, "top": 0, "width": 4480, "height": 1440},
        {"left": 0, "top": 0, "width": 1920, "height": 1080, "output": "eDP-1", "is_primary": False},
        {"left": 1920, "top": 0, "width": 2560, "height": 1440, "output": "HDMI-A-1", "is_primary": False},
    ]


def test_mss_select_monitor_matches_output_and_falls_back() -> None:
    from tracker.capture.mss_backend import select_monitor

    monitors = _fake_mss_monitors()
    assert select_monitor(monitors, "HDMI-A-1") is monitors[2]
    # Substring and case-insensitive matching, as a user would type it.
    assert select_monitor(monitors, "hdmi") is monitors[2]
    # Unknown name falls back to the primary monitor, then to the first one.
    assert select_monitor(monitors, "DP-9") is monitors[1]
    assert select_monitor(monitors, None) is monitors[1]
    assert select_monitor([{"left": 0, "top": 0, "width": 1, "height": 1}], "x") is None


def test_mss_select_output_retargets_monitor(monkeypatch) -> None:
    class FakeMss:
        monitors = _fake_mss_monitors()

        def close(self) -> None:
            pass

    import mss as mss_module

    monkeypatch.setattr(mss_module, "MSS", lambda: FakeMss())
    backend = MssBackend()
    backend.start()
    try:
        assert backend.screen_size() == Size(1920, 1080)
        assert backend.output == "eDP-1"
        assert backend.select_output("HDMI-A-1") is True
        assert backend.screen_size() == Size(2560, 1440)
        assert backend.output == "HDMI-A-1"
        # Same monitor again is a no-op, so the OCR box is not rebound.
        assert backend.select_output("HDMI-A-1") is False
        # Passing None goes back to the primary monitor.
        assert backend.select_output(None) is True
        assert backend.screen_size() == Size(1920, 1080)
    finally:
        backend.stop()


def test_mss_grab_region_is_relative_to_selected_monitor(monkeypatch) -> None:
    class FakeMss:
        monitors = _fake_mss_monitors()
        grabbed: dict[str, int] | None = None

        def close(self) -> None:
            pass

        def grab(self, target: dict[str, int]) -> np.ndarray:
            self.grabbed = dict(target)
            width, height = target["width"], target["height"]
            return np.zeros((height, width, 4), dtype=np.uint8)

    fake = FakeMss()
    import mss as mss_module

    monkeypatch.setattr(mss_module, "MSS", lambda: fake)
    backend = MssBackend(output="HDMI-A-1")
    backend.start()
    try:
        frame = backend.grab(Region(0, 1373, 704, 67))
        assert fake.grabbed == {"left": 1920, "top": 1373, "width": 704, "height": 67}
        assert frame.image.shape == (67, 704, 3)
    finally:
        backend.stop()


def test_mss_output_is_passed_through_create_backend(monkeypatch) -> None:
    import mss as mss_module

    class FakeMss:
        monitors = _fake_mss_monitors()

        def close(self) -> None:
            pass

    monkeypatch.setattr(mss_module, "MSS", lambda: FakeMss())
    backend = create_backend("mss", output="HDMI-A-1")
    assert isinstance(backend, MssBackend)
    assert backend.requested_output == "HDMI-A-1"


def test_bettercam_normalizes_bgra_and_rejects_garbage() -> None:
    from tracker.capture.bettercam_backend import BetterCamBackend

    backend = BetterCamBackend()
    bgra = np.full((4, 6, 4), 200, dtype=np.uint8)
    assert backend._normalize(bgra).shape == (4, 6, 3)
    bgr = np.full((4, 6, 3), 10, dtype=np.uint8)
    assert backend._normalize(bgr) is bgr
    with pytest.raises(CaptureError, match="empty"):
        backend._normalize(None)
    with pytest.raises(CaptureError, match="shape"):
        backend._normalize(np.zeros((4, 6), dtype=np.uint8))


def test_bettercam_grab_forwards_inclusive_region_box() -> None:
    from tracker.capture.bettercam_backend import BetterCamBackend

    class FakeCamera:
        def __init__(self) -> None:
            self.region: tuple[int, int, int, int] | None = None
            self.released = False

        def grab(self, region: tuple[int, int, int, int] | None = None):
            self.region = region
            return np.zeros((10, 20, 4), dtype=np.uint8)

        def release(self) -> None:
            self.released = True

    camera = FakeCamera()
    backend = BetterCamBackend()
    backend._camera = camera
    backend._started = True
    backend._screen_size = Size(1920, 1080)
    try:
        frame = backend.grab(Region(10, 20, 30, 40))
        # BetterCam uses inclusive (left, top, right, bottom).
        assert camera.region == (10, 20, 39, 59)
        assert frame.image.shape == (10, 20, 3)
    finally:
        backend.stop()
    assert camera.released is True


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
    # The test must not depend on a live Wayland session or the grim binary.
    backend._started = True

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
