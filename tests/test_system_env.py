"""The frozen bundle must not leak its LD_LIBRARY_PATH into system programs.

PyInstaller prepends ``_internal`` to ``LD_LIBRARY_PATH`` and stores the old
value in ``LD_LIBRARY_PATH_ORIG``. Any system binary spawned from the bundle
(``hyprctl``, ``grim``, ``xdg-open``, system ``python3``) then loads the
bundle's older libstdc++/glib/readline and dies with undefined symbols. These
tests pin the clean environment on every spawn site.
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
from pathlib import Path

import pytest

from tracker import control, overlay, visibility
from tracker.capture import grim_backend
from tracker.capture.grim_backend import GrimBackend

linux_only = pytest.mark.skipif(
    sys.platform == "win32", reason="LD_LIBRARY_PATH isolation is Linux/PyInstaller only"
)


def _frozen_env(monkeypatch, tmp_path: Path) -> None:
    internal = tmp_path / "_internal"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", f"{internal}:/custom/lib")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/custom/lib")


def _recording_run(monkeypatch, module, stdout: str | bytes = "[]") -> list[dict]:
    calls: list[dict] = []

    def fake_run(command, **kwargs):
        calls.append({"command": command, **kwargs})
        return subprocess.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    return calls


@linux_only
def test_grim_monitor_query_uses_clean_env(monkeypatch, tmp_path) -> None:
    _frozen_env(monkeypatch, tmp_path)
    backend = GrimBackend()
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(grim_backend.shutil, "which", lambda name: "/usr/bin/hyprctl")
    calls = _recording_run(monkeypatch, grim_backend)
    assert backend._hyprland_monitors() == []
    assert calls, "hyprctl was not spawned"
    assert calls[0]["env"]["LD_LIBRARY_PATH"] == "/custom/lib"


@linux_only
def test_grim_grab_uses_clean_env(monkeypatch, tmp_path) -> None:
    _frozen_env(monkeypatch, tmp_path)
    backend = GrimBackend()
    backend._output = "eDP-1"
    backend._origin = (0, 0)
    # Hermetic: _ensure_started() must not require a Wayland session or grim.
    backend._started = True
    calls = _recording_run(
        monkeypatch,
        grim_backend,
        stdout=b"P6\n2 1\n255\n" + b"\x00" * 6,
    )
    with contextlib.suppress(Exception):
        backend.grab()
    assert calls, "grim was not spawned"
    assert calls[0]["env"]["LD_LIBRARY_PATH"] == "/custom/lib"


@linux_only
def test_visibility_hyprctl_uses_clean_env(monkeypatch, tmp_path) -> None:
    _frozen_env(monkeypatch, tmp_path)
    monkeypatch.setattr(visibility.shutil, "which", lambda name: "/usr/bin/hyprctl")
    calls = _recording_run(monkeypatch, visibility)
    assert visibility._hyprctl(["monitors"]) == []
    assert calls[0]["env"]["LD_LIBRARY_PATH"] == "/custom/lib"


@linux_only
def test_overlay_hyprctl_uses_clean_env(monkeypatch, tmp_path) -> None:
    _frozen_env(monkeypatch, tmp_path)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay.shutil, "which", lambda name: "/usr/bin/hyprctl")
    calls = _recording_run(monkeypatch, overlay)
    assert overlay._hyprctl(["clients", "-j"]) == "[]"
    assert calls[0]["env"]["LD_LIBRARY_PATH"] == "/custom/lib"


@linux_only
def test_control_hyprctl_uses_clean_env(monkeypatch, tmp_path) -> None:
    _frozen_env(monkeypatch, tmp_path)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/hyprctl")
    calls = _recording_run(monkeypatch, control)
    ok, stdout, _stderr = control._hyprctl(["monitors", "-j"])
    assert ok is True and stdout == "[]"
    assert calls[0]["env"]["LD_LIBRARY_PATH"] == "/custom/lib"


@linux_only
def test_open_in_browser_prefers_clean_xdg_open(
    monkeypatch, tmp_path, desktop_script
) -> None:
    _frozen_env(monkeypatch, tmp_path)
    calls: list[dict] = []

    def fake_run(command, **kwargs):
        calls.append({"command": command, **kwargs})
        return subprocess.CompletedProcess(command, 0, "", "")

    def forbidden(url):
        raise AssertionError("webbrowser should not be used when xdg-open works")

    monkeypatch.setattr(desktop_script.subprocess, "run", fake_run)
    monkeypatch.setattr(desktop_script.shutil, "which", lambda name: "/usr/bin/xdg-open")
    monkeypatch.setattr(desktop_script.webbrowser, "open", forbidden)
    assert desktop_script.open_in_browser("http://127.0.0.1:17500/") is True
    assert calls[0]["command"] == ["/usr/bin/xdg-open", "http://127.0.0.1:17500/"]
    assert calls[0]["env"]["LD_LIBRARY_PATH"] == "/custom/lib"


def test_open_in_browser_falls_back_to_webbrowser(monkeypatch, desktop_script) -> None:
    monkeypatch.setattr(desktop_script.shutil, "which", lambda name: None)
    monkeypatch.setattr(desktop_script.webbrowser, "open", lambda url: True)
    assert desktop_script.open_in_browser("http://127.0.0.1:17500/") is True
