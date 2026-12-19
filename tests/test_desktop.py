"""Tests for the desktop shell's loopback control API."""

from __future__ import annotations

import importlib.util
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tracker.control import TrackerControl, port_open

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def desktop_script():
    path = ROOT / "scripts" / "run_desktop.py"
    spec = importlib.util.spec_from_file_location("run_desktop", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
