"""Tests for the desktop shell's loopback control API."""

from __future__ import annotations

import json
import queue
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tracker.control import TrackerControl, port_open

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture()
def app_server(tmp_path, desktop_script):
    """A desktop server serving a tiny fake dist directory."""
    (tmp_path / "index.html").write_text("<html><body>atlas</body></html>", encoding="utf-8")
    (tmp_path / "regions.json").write_text("{}", encoding="utf-8")
    control = TrackerControl(port=_free_port(), script=tmp_path / "missing.py")
    server, _thread = desktop_script.serve(
        tmp_path, control, 8765, ui_port=_free_port()
    )
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base, control
    finally:
        control.shutdown()
        server.shutdown()


def test_static_files_are_served(app_server) -> None:
    base, _control = app_server
    with urllib.request.urlopen(base + "/", timeout=3) as response:
        assert response.status == 200
        assert b"atlas" in response.read()
    with urllib.request.urlopen(base + "/regions.json", timeout=3) as response:
        assert response.status == 200


def test_path_traversal_stays_inside_root(app_server) -> None:
    base, _control = app_server
    with urllib.request.urlopen(base + "/../../etc/passwd", timeout=3) as response:
        assert b"atlas" in response.read()


def test_app_config_reports_tracker_port(app_server) -> None:
    base, _control = app_server
    with urllib.request.urlopen(base + "/app-config.json", timeout=3) as response:
        data = json.loads(response.read())
    assert data == {"trackerPort": 8765}


def test_status_endpoint_reports_stopped(app_server) -> None:
    base, _control = app_server
    with urllib.request.urlopen(base + "/api/tracker/status", timeout=3) as response:
        data = json.loads(response.read())
    assert data["available"] is True
    assert data["running"] is False
    assert data["phase"] == "stopped"


def test_control_rejects_foreign_origin(app_server) -> None:
    base, _control = app_server
    request = urllib.request.Request(
        base + "/api/tracker/start",
        method="POST",
        headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
    )
    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.urlopen(request, timeout=3)
    assert caught.value.code == 403


def test_unknown_endpoint_is_404(app_server) -> None:
    base, _control = app_server
    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.urlopen(base + "/api/tracker/nope", timeout=3)
    assert caught.value.code == 404


def test_start_without_script_reports_error(app_server) -> None:
    base, _control = app_server
    request = urllib.request.Request(
        base + "/api/tracker/start", method="POST", headers={"Content-Type": "application/json"}
    )
    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.urlopen(request, timeout=3)
    assert caught.value.code == 500
    body = json.loads(caught.value.read())
    assert "tidak ditemukan" in body["error"]


def test_port_open_is_false_for_unused_port() -> None:
    assert port_open(_free_port(), timeout=0.1) is False


def test_desktop_script_defaults_to_any_free_port(desktop_script) -> None:
    args = desktop_script.build_parser().parse_args([])
    assert args.port == 0
    assert args.tracker_port == 8765
    assert args.backend == "auto"
    assert args.output is None
    assert args.game_class is None


def test_desktop_parser_accepts_output_and_game_class(desktop_script) -> None:
    args = desktop_script.build_parser().parse_args(
        ["--output", "HDMI-A-1", "--game-class", "mygame,other"]
    )
    assert args.output == "HDMI-A-1"
    assert args.game_class == "mygame,other"


def test_desktop_parser_accepts_doctor_and_browser(desktop_script) -> None:
    args = desktop_script.build_parser().parse_args(["--doctor", "--browser"])
    assert args.doctor is True
    assert args.browser is True
    assert desktop_script.build_parser().parse_args([]).doctor is False


def test_desktop_version_flag(desktop_script, capsys) -> None:
    from tracker import __version__

    with pytest.raises(SystemExit) as caught:
        desktop_script.build_parser().parse_args(["--version"])
    assert caught.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_desktop_main_runs_doctor_before_starting_server(
    desktop_script, monkeypatch
) -> None:
    calls = []
    monkeypatch.setattr(
        desktop_script, "run_doctor", lambda: calls.append("doctor") or 0
    )
    assert desktop_script.main(["--doctor"]) == 0
    assert calls == ["doctor"]


def test_window_helper_command_includes_url_and_storage(
    desktop_script, tmp_path
) -> None:
    command = desktop_script.window_helper_command(
        "/usr/bin/python3",
        tmp_path / "window_helper.py",
        "http://127.0.0.1:17500/",
        storage=tmp_path / "data",
    )
    assert command[0] == "/usr/bin/python3"
    assert command[1] == str(tmp_path / "window_helper.py")
    assert command[command.index("--url") + 1] == "http://127.0.0.1:17500/"
    assert command[command.index("--storage") + 1] == str(tmp_path / "data")
    assert command[command.index("--title") + 1] == desktop_script.APP_TITLE


def test_run_window_helper_returns_exit_status_and_cleans_up(
    desktop_script, tmp_path
) -> None:
    control = TrackerControl(port=_free_port(), script=tmp_path / "missing.py")
    overlay = desktop_script.OverlayController(url="http://127.0.0.1:1/")
    assert (
        desktop_script.run_window_helper(
            [sys.executable, "-c", "pass"], control, overlay, None
        )
        == 0
    )
    assert (
        desktop_script.run_window_helper(
            [sys.executable, "-c", "raise SystemExit(4)"], control, overlay, None
        )
        == 1
    )


def test_browser_mode_opens_browser_and_shuts_down(
    desktop_script, monkeypatch, capsys
) -> None:
    class DoneEvent:
        def __init__(self) -> None:
            self.waits = 0

        def set(self) -> None:
            return None

        def wait(self, timeout: float | None = None) -> bool:
            self.waits += 1
            return True

    opened = []
    monkeypatch.setattr(
        desktop_script,
        "open_in_browser",
        lambda url: opened.append(url) or True,
    )
    monkeypatch.setattr(desktop_script.threading, "Event", DoneEvent)
    control = TrackerControl(port=_free_port(), script=Path("/missing.py"))
    assert desktop_script.browser_mode("http://127.0.0.1:17500/", control) == 0
    assert opened == ["http://127.0.0.1:17500/"]
    assert "UI dibuka di browser" in capsys.readouterr().out


def test_tracker_control_forwards_monitor_and_game_class(tmp_path) -> None:
    control = TrackerControl(
        script=tmp_path / "tracker.py",
        port=9999,
        output="HDMI-A-1",
        game_class="mygame,other",
    )
    args = control._args()
    assert args[args.index("--output") + 1] == "HDMI-A-1"
    assert args[args.index("--game-class") + 1] == "mygame,other"
    assert control._command() == [control.python, str(tmp_path / "tracker.py")]


def test_frozen_tracker_reinvokes_bundle_with_run_tracker(tmp_path) -> None:
    control = TrackerControl(
        script=tmp_path / "tracker.py",
        frozen=True,
        output="HDMI-A-1",
    )
    assert control._command() == [sys.executable, "--run-tracker"]
    assert control._args()[0] == "--backend"
    # The frozen path has no loose script on disk, so it must not be checked.
    assert not (tmp_path / "tracker.py").exists()


def test_frozen_start_reaches_spawn_without_loose_script(tmp_path, monkeypatch) -> None:
    control = TrackerControl(script=tmp_path / "missing.py", frozen=True)
    seen: dict[str, object] = {}

    class FakeProcess:
        pid = 1234
        stdout = None
        stderr = None

        def wait(self, timeout=None) -> int:
            return 0

        def poll(self) -> int:
            return 0

    def fake_popen(command, **kwargs):
        seen["command"] = command
        seen["cwd"] = kwargs.get("cwd")
        return FakeProcess()

    monkeypatch.setattr("tracker.control.subprocess.Popen", fake_popen)
    monkeypatch.setattr("tracker.control.reveal_share_picker", lambda: None)
    result = control.start()
    assert result == {"ok": True}
    command = seen["command"]
    assert command[:2] == [sys.executable, "--run-tracker"]
    assert seen["cwd"] == str(Path.home())
    control.shutdown()


def test_loopback_detection(desktop_script) -> None:
    assert desktop_script.is_loopback("127.0.0.1")
    assert desktop_script.is_loopback("::1")
    assert not desktop_script.is_loopback("192.168.1.40")


class _FakeOverlayWindow:
    """Stand-in for a pywebview Window used by the overlay controller tests."""

    def __init__(self, title: str, url: str, **options: object) -> None:
        self.title = title
        self.url = url
        self.options = options
        self.destroyed = False
        self.moved: list[tuple[int, int]] = []
        self.native = object()
        self.events = _FakeEvents()

    def move(self, x: int, y: int) -> None:
        self.moved.append((x, y))

    def destroy(self) -> None:
        self.destroyed = True


class _FakeEvents:
    def __init__(self) -> None:
        self.shown = _FakeEvent()


class _FakeEvent:
    def wait(self, timeout: float | None = None) -> bool:
        return True


class _FakeScreen:
    def __init__(self, x: int, y: int, width: int, height: int) -> None:
        self.x = x
        self.y = y
        self.width = width
        self.height = height


def test_overlay_url_marks_the_compact_view(desktop_script) -> None:
    assert desktop_script.overlay_url("http://127.0.0.1:17500/") == (
        "http://127.0.0.1:17500/?overlay=1"
    )
    assert desktop_script.overlay_url("http://127.0.0.1:17500/?ws=ws://x:1") == (
        "http://127.0.0.1:17500/?ws=ws://x:1&overlay=1"
    )


def test_overlay_controller_starts_positions_pins_and_stops(desktop_script, monkeypatch) -> None:
    created: list[_FakeOverlayWindow] = []
    pinned: list[str] = []
    placed: list[tuple[int, int, str]] = []

    def factory(title: str, url: str, **options: object):
        window = _FakeOverlayWindow(title, url, **options)
        created.append(window)
        return window

    controller = desktop_script.OverlayController(
        url="http://127.0.0.1:17500/",
        monitor="HDMI-A-1",
        screens_provider=lambda: [_FakeScreen(0, 0, 1920, 1080), _FakeScreen(1920, 0, 2560, 1440)],
        pin=lambda title: pinned.append(title) or True,
        place=lambda x, y, title: placed.append((x, y, title)) or True,
        pass_through=lambda native, enabled: True,
        settle_seconds=0.0,
    )
    controller.attach(factory)
    # Monitor rect comes from hyprctl; stub it for the test.
    monkeypatch.setattr(
        desktop_script.overlay_helpers,
        "monitor_rect",
        lambda name=None: desktop_script.overlay_helpers.Rect(1920, 0, 2560, 1440),
    )
    monkeypatch.setattr(
        desktop_script.overlay_helpers, "monitor_name", lambda name=None: "HDMI-A-1"
    )
    status = controller.start()
    assert status["ok"] is True
    assert status["running"] is True
    assert status["monitor"] == "HDMI-A-1"
    assert len(created) == 1
    window = created[0]
    assert window.url.endswith("?overlay=1")
    assert window.options["frameless"] is True
    assert window.options["on_top"] is True
    assert window.options["focus"] is False
    assert window.options["screen"] is not None
    # Position is relative to the second monitor (width minus overlay/margin).
    expected_x = 2560 - desktop_script.overlay_helpers.OVERLAY_WIDTH - desktop_script.overlay_helpers.OVERLAY_MARGIN
    assert window.options["x"] == expected_x
    assert window.options["y"] == desktop_script.overlay_helpers.OVERLAY_MARGIN
    # Hyprland placement uses absolute layout coordinates.
    assert placed == [
        (1920 + expected_x, desktop_script.overlay_helpers.OVERLAY_MARGIN, desktop_script.overlay_helpers.OVERLAY_TITLE)
    ]
    assert pinned == [desktop_script.overlay_helpers.OVERLAY_TITLE]

    # Starting again is a no-op.
    assert controller.start()["ok"] is True
    assert len(created) == 1

    result = controller.set_click_through(True)
    assert result["ok"] is True
    assert result["clickThrough"] is True

    stopped = controller.stop()
    assert stopped["running"] is False
    assert window.destroyed is True
    assert controller.status()["running"] is False


def test_overlay_controller_configures_the_overlay_in_one_hyprland_call(desktop_script, monkeypatch) -> None:
    configured: list[tuple[int, int, int, int, str]] = []

    def factory(title: str, url: str, **options: object):
        return _FakeOverlayWindow(title, url, **options)

    controller = desktop_script.OverlayController(
        url="http://127.0.0.1:17500/",
        screens_provider=lambda: [_FakeScreen(1920, 0, 2560, 1440)],
        configure=lambda x, y, width, height, title: configured.append((x, y, width, height, title)) or True,
        pass_through=lambda native, enabled: True,
        settle_seconds=0.0,
    )
    monkeypatch.setattr(
        desktop_script.overlay_helpers,
        "place_on_hyprland",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("place should not run")),
    )
    monkeypatch.setattr(
        desktop_script.overlay_helpers,
        "pin_on_hyprland",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("pin should not run")),
    )
    controller.attach(factory)
    controller._target_rect = lambda: (desktop_script.overlay_helpers.Rect(1920, 0, 2560, 1440), "HDMI-A-1")  # type: ignore[method-assign]
    started = controller.start()
    assert started["ok"] is True
    assert started["placement"] == "hyprland"
    expected_x = 1920 + 2560 - desktop_script.overlay_helpers.OVERLAY_WIDTH - desktop_script.overlay_helpers.OVERLAY_MARGIN
    assert configured == [
        (
            expected_x,
            desktop_script.overlay_helpers.OVERLAY_MARGIN,
            desktop_script.overlay_helpers.OVERLAY_WIDTH,
            desktop_script.overlay_helpers.OVERLAY_HEIGHT,
            desktop_script.overlay_helpers.OVERLAY_TITLE,
        )
    ]
    controller.stop()


def test_overlay_controller_falls_back_to_window_move_off_hyprland(desktop_script) -> None:
    created: list[_FakeOverlayWindow] = []
    controller = desktop_script.OverlayController(
        url="http://127.0.0.1:17500/",
        screens_provider=lambda: [_FakeScreen(0, 0, 1920, 1080)],
        pin=lambda title: False,
        place=lambda x, y, title: False,
        pass_through=lambda native, enabled: True,
        settle_seconds=0.0,
    )
    controller.attach(lambda title, url, **options: created.append(_FakeOverlayWindow(title, url, **options)) or created[-1])
    controller._target_rect = lambda: (desktop_script.overlay_helpers.Rect(0, 0, 1920, 1080), "eDP-1")  # type: ignore[method-assign]
    assert controller.start()["ok"] is True
    # GTK move() is the fallback when the compositor has no placement API.
    assert created[0].moved == [
        (1920 - desktop_script.overlay_helpers.OVERLAY_WIDTH - desktop_script.overlay_helpers.OVERLAY_MARGIN, desktop_script.overlay_helpers.OVERLAY_MARGIN)
    ]
    controller.stop()


def test_overlay_controller_uses_platform_placement_off_hyprland(
    desktop_script, monkeypatch
) -> None:
    created: list[_FakeOverlayWindow] = []
    monkeypatch.setattr(desktop_script, "_on_hyprland", lambda: False)
    monkeypatch.setattr(
        desktop_script.overlay_helpers,
        "configure_on_hyprland",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("hyprland configure should not run")),
    )
    controller = desktop_script.OverlayController(
        url="http://127.0.0.1:17500/",
        screens_provider=lambda: [_FakeScreen(0, 0, 1920, 1080), _FakeScreen(1920, 0, 2560, 1440)],
        pass_through=lambda native, enabled: True,
        settle_seconds=0.0,
    )
    controller.attach(
        lambda title, url, **options: created.append(_FakeOverlayWindow(title, url, **options))
        or created[-1]
    )
    controller._target_rect = lambda: (
        desktop_script.overlay_helpers.Rect(1920, 0, 2560, 1440),
        "HDMI-A-1",
    )  # type: ignore[method-assign]
    status = controller.start()
    assert status["ok"] is True
    assert status["placement"] == "window"
    assert status["monitor"] == "HDMI-A-1"
    expected_x = 1920 + 2560 - desktop_script.overlay_helpers.OVERLAY_WIDTH - desktop_script.overlay_helpers.OVERLAY_MARGIN
    assert created[0].moved == [(expected_x, desktop_script.overlay_helpers.OVERLAY_MARGIN)]
    assert created[0].options["x"] == 2560 - desktop_script.overlay_helpers.OVERLAY_WIDTH - desktop_script.overlay_helpers.OVERLAY_MARGIN
    controller.stop()


def test_overlay_controller_is_honest_on_wayland_without_placement_api(
    desktop_script, monkeypatch
) -> None:
    created: list[_FakeOverlayWindow] = []
    monkeypatch.setattr(desktop_script, "_on_hyprland", lambda: False)
    controller = desktop_script.OverlayController(
        url="http://127.0.0.1:17500/",
        pass_through=lambda native, enabled: True,
        settle_seconds=0.0,
    )
    controller.attach(
        lambda title, url, **options: created.append(_FakeOverlayWindow(title, url, **options))
        or created[-1]
    )
    controller._target_rect = lambda: (None, None)  # type: ignore[method-assign]
    status = controller.start()
    assert status["ok"] is True
    # No fake "pinned on monitor game" claim when the compositor owns placement.
    assert status["monitor"] is None
    assert status["placement"] == "default"
    assert created[0].moved == []
    assert "screen" not in created[0].options
    controller.stop()
    assert controller.status()["placement"] is None


def test_overlay_controller_reports_unavailable_without_factory(desktop_script) -> None:
    controller = desktop_script.OverlayController(url="http://127.0.0.1:17500/")
    assert controller.status()["available"] is False
    result = controller.start()
    assert result["ok"] is False
    assert "belum siap" in result["error"]
    # Stopping an unstarted overlay is harmless.
    assert controller.stop()["ok"] is True


def test_overlay_controller_factory_failure_is_reported(desktop_script) -> None:
    def factory(*_args: object, **_kwargs: object):
        raise RuntimeError("no display")

    controller = desktop_script.OverlayController(url="http://127.0.0.1:17500/")
    controller.attach(factory)
    controller._target_rect = lambda: (None, None)  # type: ignore[method-assign]
    result = controller.start()
    assert result["ok"] is False
    assert "no display" in result["error"]
    assert controller.status()["running"] is False


def test_overlay_endpoints_work_without_controller(desktop_script, tmp_path) -> None:
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    control = TrackerControl(port=_free_port(), script=tmp_path / "missing.py")
    server, _thread = desktop_script.serve(tmp_path, control, 8765, ui_port=_free_port())
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/api/overlay/status", timeout=3) as response:
            data = json.loads(response.read())
        assert data == {
            "available": False,
            "running": False,
            "clickThrough": False,
            "error": None,
            "hotkey": {
                "available": False,
                "backend": "none",
                "keys": desktop_script.DEFAULT_HOTKEY_KEYS,
                "bindings": [],
                "notes": ["global hotkeys disabled"],
            },
        }
    finally:
        control.shutdown()
        server.shutdown()


def test_overlay_endpoints_start_and_stop(desktop_script, tmp_path) -> None:
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    control = TrackerControl(port=_free_port(), script=tmp_path / "missing.py")
    created: list[_FakeOverlayWindow] = []

    def factory(title: str, url: str, **options: object):
        window = _FakeOverlayWindow(title, url, **options)
        created.append(window)
        return window

    overlay = desktop_script.OverlayController(
        url="http://127.0.0.1:1/",
        screens_provider=lambda: [_FakeScreen(0, 0, 1920, 1080)],
        pin=lambda title: True,
        pass_through=lambda native, enabled: True,
        settle_seconds=0.0,
    )
    overlay.attach(factory)
    overlay._target_rect = lambda: (None, None)  # type: ignore[method-assign]
    server, _thread = desktop_script.serve(
        tmp_path, control, 8765, ui_port=_free_port(), overlay=overlay
    )
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/api/overlay/status", timeout=3) as response:
            assert json.loads(response.read())["available"] is True

        request = urllib.request.Request(
            base + "/api/overlay/start",
            data=json.dumps({"clickThrough": True}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            data = json.loads(response.read())
        assert data["ok"] is True
        assert data["running"] is True
        assert data["clickThrough"] is True
        assert len(created) == 1

        request = urllib.request.Request(
            base + "/api/overlay/click-through",
            data=json.dumps({"clickThrough": False}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            data = json.loads(response.read())
        assert data["ok"] is True
        assert data["clickThrough"] is False

        request = urllib.request.Request(
            base + "/api/overlay/stop", method="POST", headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            data = json.loads(response.read())
        assert data["running"] is False
        assert created[0].destroyed is True
    finally:
        control.shutdown()
        server.shutdown()


def test_overlay_click_through_requires_a_boolean(desktop_script, tmp_path) -> None:
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    control = TrackerControl(port=_free_port(), script=tmp_path / "missing.py")
    overlay = desktop_script.OverlayController(url="http://127.0.0.1:1/")
    overlay.attach(lambda *a, **k: _FakeOverlayWindow(*a, **k))
    server, _thread = desktop_script.serve(
        tmp_path, control, 8765, ui_port=_free_port(), overlay=overlay
    )
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        request = urllib.request.Request(
            base + "/api/overlay/click-through",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=3)
        assert caught.value.code == 400
    finally:
        control.shutdown()
        server.shutdown()


def test_ui_port_prefers_a_stable_default(desktop_script, monkeypatch) -> None:
    # A stable origin is what keeps localStorage between launches. Pick a free
    # "default" so the test also passes while the real app is running on 17500.
    preferred = _free_port()
    monkeypatch.setattr(desktop_script, "DEFAULT_UI_PORT", preferred)
    port = desktop_script.find_free_port(desktop_script.DEFAULT_UI_PORT)
    assert port == preferred
    # A busy preferred port must not crash the app; it falls back to any port.
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        taken = int(busy.getsockname()[1])
        fallback = desktop_script.find_free_port(taken)
        assert fallback != taken
        assert fallback > 0


def test_storage_path_is_per_user(desktop_script) -> None:
    path = desktop_script.default_storage_path()
    assert path.is_absolute()
    assert "astral" in str(path).lower() or "Astral" in str(path)


def test_webkit_fallback_reaches_system_site_packages(
    desktop_script, monkeypatch
) -> None:
    """A venv without PyGObject must still find the distro's ``gi`` module."""
    import builtins
    import sys

    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    candidate = next(
        (
            f"{base}/{version}/site-packages"
            for base in ("/usr/lib", "/usr/local/lib", "/usr/lib64")
            if (Path(base) / version / "site-packages" / "gi").is_dir()
        ),
        None,
    )
    if candidate is None:
        pytest.skip("PyGObject is not installed system-wide")
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != candidate])
    monkeypatch.delitem(sys.modules, "gi", raising=False)
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        # Fail the first ``import gi`` exactly like a venv without PyGObject.
        if name == "gi" and candidate not in sys.path:
            raise ImportError("simulated: system site-packages not on sys.path")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert desktop_script.ensure_webkit_available() is True
    assert candidate in sys.path


def test_helper_overlay_window_forwards_protocol_commands(desktop_script, monkeypatch) -> None:
    sent: list[dict] = []

    class FakeChannel:
        def __init__(self) -> None:
            self.closed = False

        def request(self, payload, timeout=6.0):
            sent.append(payload)
            cmd = payload["cmd"]
            if cmd == "overlay-start":
                return {"ok": True, "running": True, "passThrough": payload.get("clickThrough", False)}
            if cmd == "overlay-click-through":
                return {"ok": True, "running": True, "passThrough": payload["enabled"]}
            return {"ok": True, "running": cmd != "overlay-stop"}

        def close(self) -> None:
            self.closed = True

    channel = FakeChannel()
    window = desktop_script.HelperOverlayWindow(
        channel,
        "Astral Atlas Overlay",
        "http://127.0.0.1:17500/?overlay=1",
        width=360,
        height=400,
        x=100,
        y=24,
    )
    assert sent[0] == {
        "cmd": "overlay-start",
        "url": "http://127.0.0.1:17500/?overlay=1",
        "title": "Astral Atlas Overlay",
        "width": 360,
        "height": 400,
        "x": 100,
        "y": 24,
        "clickThrough": False,
        "opacity": 1.0,
    }
    assert window.events.shown.wait(0) is True
    assert window.set_pass_through(True) is True
    assert sent[-1] == {"cmd": "overlay-click-through", "enabled": True}
    window.move(120, 40)
    assert sent[-1] == {"cmd": "overlay-move", "x": 120, "y": 40}
    window.destroy()
    assert sent[-1] == {"cmd": "overlay-stop"}
    window.destroy()
    assert [item["cmd"] for item in sent].count("overlay-stop") == 1


def test_helper_overlay_window_raises_when_helper_rejects(desktop_script) -> None:
    class RejectingChannel:
        def request(self, payload, timeout=6.0):
            return {"ok": False, "error": "url kosong"}

        def close(self) -> None:
            pass

    with pytest.raises(RuntimeError, match="url kosong"):
        desktop_script.HelperOverlayWindow(
            RejectingChannel(), "t", "http://127.0.0.1:1/", width=1, height=1
        )


def test_overlay_controller_uses_direct_pass_through_for_helper_windows(desktop_script) -> None:
    calls: list[bool] = []

    class HelperWindow:
        def __init__(self, title, url, **options):
            self.options = options
            self.events = desktop_script._HelperEvents()
            self.events.shown.set()

        def set_pass_through(self, enabled: bool) -> bool:
            calls.append(enabled)
            return True

        def move(self, x: int, y: int) -> None:
            pass

        def destroy(self) -> None:
            pass

    controller = desktop_script.OverlayController(
        url="http://127.0.0.1:17500/",
        pin=lambda title: True,
        place=lambda x, y, title: True,
        pass_through=lambda native, enabled: False,
        settle_seconds=0.0,
    )
    controller.attach(HelperWindow)
    controller._target_rect = lambda: (None, None)  # type: ignore[method-assign]
    assert controller.start()["ok"] is True
    assert controller.set_click_through(True)["applied"] is True
    assert calls == [True]
    controller.stop()


def test_overlay_border_move_and_resize_use_the_window(
    desktop_script, monkeypatch
) -> None:
    # The pywebview path must resize through the window object. Keep the test
    # independent of a live Hyprland session (and of any open overlay window).
    monkeypatch.setattr(
        desktop_script.overlay_helpers,
        "resize_on_hyprland",
        lambda *args, **kwargs: False,
    )
    calls = []

    class BorderWindow:
        def __init__(self):
            self.events = desktop_script._HelperEvents()
            self.events.shown.set()

        def nudge(self, dx, dy):
            calls.append(("nudge", dx, dy))
            return {"ok": True}

        def resize(self, width, height):
            calls.append(("resize", width, height))
            return {"ok": True}

        def destroy(self):
            pass

    controller = desktop_script.OverlayController(url="http://127.0.0.1:1/")
    controller.attach(lambda *a, **k: BorderWindow())
    controller._target_rect = lambda: (None, None)  # type: ignore[method-assign]
    assert controller.start()["ok"] is True
    assert controller.border_move(12, -4) == {"ok": True}
    assert controller.border_resize(520, 300) == {"ok": True, "width": 520, "height": 300}
    assert calls == [("nudge", 12, -4), ("resize", 520, 300)]
    # Minimum size is enforced.
    assert controller.border_resize(10, 10)["width"] == 220
    assert controller.border_resize(10, 10)["height"] == 160
    controller.stop()


def test_overlay_border_actions_without_a_window_report_failure(desktop_script) -> None:
    controller = desktop_script.OverlayController(url="http://127.0.0.1:1/")
    assert controller.border_move(1, 1)["ok"] is False
    assert controller.border_resize(300, 300)["ok"] is False


def test_overlay_bridge_exposes_move_and_resize(desktop_script) -> None:
    calls = []

    class FakeController:
        def border_move(self, dx, dy):
            calls.append(("move", dx, dy))
            return {"ok": True}

        def border_resize(self, width, height):
            calls.append(("resize", width, height))
            return {"ok": True}

    bridge = desktop_script.OverlayBridge(FakeController())
    assert bridge.move_overlay(3, 4) == {"ok": True}
    assert bridge.resize_overlay(500, 320) == {"ok": True}
    assert calls == [("move", 3, 4), ("resize", 500, 320)]


def test_helper_channel_handles_ready_and_requests_over_a_real_pipe(desktop_script) -> None:
    script = (
        "import json, sys\n"
        f"prefix = {desktop_script.HELPER_PREFIX!r}\n"
        "sys.stdout.write('noise\\n' + prefix + json.dumps({'event': 'ready'}) + '\\n')\n"
        "sys.stdout.flush()\n"
        "for raw in sys.stdin:\n"
        "    payload = json.loads(raw)\n"
        "    reply = {'id': payload['id'], 'ok': True, 'echo': payload.get('cmd')}\n"
        "    sys.stdout.write(prefix + json.dumps(reply) + '\\n')\n"
        "    sys.stdout.flush()\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    try:
        channel = desktop_script.HelperChannel(process, desktop_script.HELPER_PREFIX)
        assert channel.wait_ready(timeout=5.0) is True
        response = channel.request({"cmd": "overlay-start"})
        assert response == {"id": "r1", "ok": True, "echo": "overlay-start"}
        channel.close()
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_helper_channel_reports_timeout_and_exit(desktop_script) -> None:
    process = subprocess.Popen(
        [sys.executable, "-c", "pass"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    try:
        channel = desktop_script.HelperChannel(process, desktop_script.HELPER_PREFIX)
        assert channel.wait_ready(timeout=2.0) is False
        assert channel.request({"cmd": "overlay-start"}, timeout=0.2) is None
        channel.close()
    finally:
        process.wait(timeout=5)


class _FakeHotkeys:
    def __init__(self) -> None:
        self.keys = {"quick-mark": "ALT + Q"}
        self._bindings = [
            {"action": "quick-mark", "key": "ALT + Q", "registered": True, "note": ""}
        ]
        self.set_keys_calls: list[dict[str, str]] = []

    def bindings(self) -> list[dict[str, object]]:
        return list(self._bindings)

    def status(self) -> dict[str, object]:
        return {
            "available": True,
            "backend": "fake",
            "keys": dict(self.keys),
            "bindings": self.bindings(),
            "notes": [],
        }

    def set_keys(self, keys: dict[str, str]) -> dict[str, object]:
        self.set_keys_calls.append(dict(keys))
        self.keys = dict(keys)
        self._bindings = [
            {"action": action, "key": spec, "registered": True, "note": ""}
            for action, spec in keys.items()
        ]
        return self.status()


def test_event_hub_fans_out_to_every_subscriber(desktop_script) -> None:
    hub = desktop_script.EventHub()
    first = hub.subscribe()
    second = hub.subscribe()
    hub.publish({"type": "quick-mark"})
    assert first.get_nowait() == {"type": "quick-mark"}
    assert second.get_nowait() == {"type": "quick-mark"}
    hub.unsubscribe(first)
    hub.publish({"type": "second"})
    assert second.get_nowait() == {"type": "second"}
    with pytest.raises(queue.Empty):
        first.get_nowait()


def test_hotkey_endpoint_publishes_quick_mark_over_sse(desktop_script, tmp_path) -> None:
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    control = TrackerControl(port=_free_port(), script=tmp_path / "missing.py")
    server, _thread = desktop_script.serve(tmp_path, control, 8765, ui_port=_free_port())
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        stream = socket.create_connection(("127.0.0.1", port), timeout=3)
        stream.settimeout(3)
        stream.sendall(
            b"GET /api/events HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept: text/event-stream\r\n\r\n"
        )
        buffered = b""
        while b": connected" not in buffered:
            buffered += stream.recv(4096)

        request = urllib.request.Request(
            base + "/api/hotkey/quick-mark", method="POST", data=b""
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            assert json.loads(response.read()) == {"ok": True, "action": "quick-mark"}

        while b"data:" not in buffered:
            buffered += stream.recv(4096)
        stream.close()
        lines = [line for line in buffered.decode().splitlines() if line.startswith("data:")]
        assert json.loads(lines[-1][len("data:") :]) == {"type": "quick-mark"}
    finally:
        control.shutdown()
        server.shutdown()


def test_hotkey_status_and_overlay_actions(desktop_script, tmp_path) -> None:
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    control = TrackerControl(port=_free_port(), script=tmp_path / "missing.py")
    overlay = desktop_script.OverlayController(
        url="http://127.0.0.1:1/",
        screens_provider=lambda: [_FakeScreen(0, 0, 1920, 1080)],
        pin=lambda title: True,
        pass_through=lambda native, enabled: True,
        settle_seconds=0.0,
    )
    overlay.attach(lambda *a, **k: _FakeOverlayWindow(*a, **k))
    overlay._target_rect = lambda: (None, None)  # type: ignore[method-assign]
    manager = _FakeHotkeys()
    server, _thread = desktop_script.serve(
        tmp_path, control, 8765, ui_port=_free_port(), overlay=overlay, hotkeys=manager
    )
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/api/hotkey/status", timeout=3) as response:
            data = json.loads(response.read())
        assert data == {
            "available": True,
            "backend": "fake",
            "keys": {"quick-mark": "ALT + Q"},
            "bindings": [
                {"action": "quick-mark", "key": "ALT + Q", "registered": True, "note": ""}
            ],
            "notes": [],
        }

        with urllib.request.urlopen(base + "/api/overlay/status", timeout=3) as response:
            assert json.loads(response.read())["hotkey"] == manager.status()

        request = urllib.request.Request(
            base + "/api/hotkey/keys",
            data=json.dumps({"keys": {"quick-mark": "CTRL + F9"}}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        saved: list[dict] = []
        original_save = desktop_script.save_hotkey_keys
        desktop_script.save_hotkey_keys = lambda keys: saved.append(dict(keys)) or True
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                data = json.loads(response.read())
        finally:
            desktop_script.save_hotkey_keys = original_save
        expected_keys = {
            **desktop_script.DEFAULT_HOTKEY_KEYS,
            "quick-mark": "CTRL + F9",
        }
        assert data["ok"] is True
        assert data["keys"] == expected_keys
        assert manager.set_keys_calls == [expected_keys]
        assert saved == [expected_keys]

        bad = urllib.request.Request(
            base + "/api/hotkey/keys",
            data=json.dumps({"keys": {"quick-mark": "HYPER + Q"}}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(bad, timeout=3)
        assert caught.value.code == 400

        request = urllib.request.Request(
            base + "/api/overlay/start", method="POST", data=b"{}",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            assert json.loads(response.read())["running"] is True

        request = urllib.request.Request(
            base + "/api/hotkey/toggle-click-through", method="POST", data=b""
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            data = json.loads(response.read())
        assert data["ok"] is True
        assert data["clickThrough"] is True
        assert overlay.status()["clickThrough"] is True

        request = urllib.request.Request(
            base + "/api/hotkey/toggle-overlay", method="POST", data=b""
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            assert response.status == 202
        deadline = time.monotonic() + 3
        while overlay.status()["running"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert overlay.status()["running"] is False

        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(
                urllib.request.Request(base + "/api/hotkey/nope", method="POST", data=b""),
                timeout=3,
            )
        assert caught.value.code == 404
    finally:
        control.shutdown()
        server.shutdown()


def test_hotkey_settings_round_trip_and_validation(tmp_path, desktop_script) -> None:
    path = tmp_path / "settings.json"
    assert desktop_script.load_hotkey_keys(path) == desktop_script.DEFAULT_HOTKEY_KEYS

    keys = {"quick-mark": "CTRL + F9", "toggle-overlay": "ALT + M"}
    assert desktop_script.save_hotkey_keys(keys, path) is True
    loaded = desktop_script.load_hotkey_keys(path)
    assert loaded["quick-mark"] == "CTRL + F9"
    assert loaded["toggle-overlay"] == "ALT + M"
    assert loaded["toggle-click-through"] == desktop_script.DEFAULT_HOTKEY_KEYS["toggle-click-through"]

    assert desktop_script.merge_hotkey_keys(desktop_script.DEFAULT_HOTKEY_KEYS, "bad") is None
    assert desktop_script.merge_hotkey_keys(desktop_script.DEFAULT_HOTKEY_KEYS, {"nope": "ALT + Q"}) is None
    assert desktop_script.merge_hotkey_keys(desktop_script.DEFAULT_HOTKEY_KEYS, {"quick-mark": "HYPER + Q"}) is None
    # Corrupt settings fall back to defaults instead of crashing startup.
    path.write_text("{not json", encoding="utf-8")
    assert desktop_script.load_hotkey_keys(path) == desktop_script.DEFAULT_HOTKEY_KEYS


def test_collected_store_persists_and_deduplicates(tmp_path, desktop_script) -> None:
    path = tmp_path / "collected.json"
    store = desktop_script.CollectedStore(path)
    assert store.snapshot() == {"ids": [], "revision": 0}
    assert store.toggle("1:1") == {"ids": ["1:1"], "revision": 1}
    assert store.toggle("1:2") == {"ids": ["1:1", "1:2"], "revision": 2}
    assert store.toggle("1:1") == {"ids": ["1:2"], "revision": 3}

    reloaded = desktop_script.CollectedStore(path)
    assert reloaded.snapshot() == {"ids": ["1:2"], "revision": 0}

    replaced = reloaded.replace(["1:2", "1:3", "1:2", "", 7])
    assert replaced == {"ids": ["1:2", "1:3"], "revision": 1}
    assert json.loads(path.read_text(encoding="utf-8"))["ids"] == ["1:2", "1:3"]
    assert reloaded.clear() == {"ids": [], "revision": 2}
    assert desktop_script.CollectedStore(path).snapshot()["ids"] == []


def test_collected_api_broadcasts_changes_over_sse(desktop_script, tmp_path) -> None:
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    control = TrackerControl(port=_free_port(), script=tmp_path / "missing.py")
    store = desktop_script.CollectedStore(tmp_path / "collected.json")
    server, _thread = desktop_script.serve(
        tmp_path, control, 8765, ui_port=_free_port(), collected=store
    )
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        with urllib.request.urlopen(base + "/api/collected/", timeout=3) as response:
            assert json.loads(response.read()) == {"ids": [], "revision": 0}

        stream = socket.create_connection(("127.0.0.1", port), timeout=3)
        stream.settimeout(3)
        stream.sendall(
            b"GET /api/events HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept: text/event-stream\r\n\r\n"
        )
        buffered = b""
        while b": connected" not in buffered:
            buffered += stream.recv(4096)

        request = urllib.request.Request(
            base + "/api/collected/toggle",
            data=json.dumps({"id": "1:185", "source": "main"}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            assert json.loads(response.read()) == {
                "ok": True,
                "ids": ["1:185"],
                "revision": 1,
            }

        while b"collected-changed" not in buffered:
            buffered += stream.recv(4096)
        stream.close()
        lines = [line for line in buffered.decode().splitlines() if line.startswith("data:")]
        assert json.loads(lines[-1][len("data:") :]) == {
            "type": "collected-changed",
            "ids": ["1:185"],
            "revision": 1,
            "source": "main",
        }

        with urllib.request.urlopen(base + "/api/collected/", timeout=3) as response:
            assert json.loads(response.read()) == {"ids": ["1:185"], "revision": 1}
        assert json.loads((tmp_path / "collected.json").read_text(encoding="utf-8")) == {
            "revision": 1,
            "ids": ["1:185"],
        }

        request = urllib.request.Request(
            base + "/api/collected/toggle",
            data=json.dumps({"id": ""}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=3)
        assert caught.value.code == 400

        request = urllib.request.Request(
            base + "/api/collected/clear",
            data=json.dumps({"source": "overlay"}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            assert json.loads(response.read())["ids"] == []
    finally:
        control.shutdown()
        server.shutdown()


def test_bind_overlay_to_main_window_closes_the_overlay(desktop_script) -> None:
    class FakeEvent:
        def __init__(self) -> None:
            self.handlers = []

        def __iadd__(self, handler):
            self.handlers.append(handler)
            return self

        def fire(self) -> None:
            for handler in self.handlers:
                handler()

    class FakeWindow:
        def __init__(self) -> None:
            self.events = type("Events", (), {})()
            self.events.closed = FakeEvent()

    stopped: list[bool] = []

    class FakeOverlay:
        def stop(self):
            stopped.append(True)
            return {"ok": True}

    window = FakeWindow()
    assert desktop_script.bind_overlay_to_main_window(window, FakeOverlay()) is True
    window.events.closed.fire()
    assert stopped == [True]
    # A window without events is harmless.
    assert desktop_script.bind_overlay_to_main_window(object(), FakeOverlay()) is False
