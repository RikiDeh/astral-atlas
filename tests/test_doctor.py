"""Tests for the runtime doctor and system WebKitGTK helper discovery."""

from __future__ import annotations

import stat
import sys
from pathlib import Path

import pytest

from tracker import doctor

posix_stub = pytest.mark.skipif(
    sys.platform == "win32", reason="uses POSIX shell-script stubs as fake python"
)


def test_read_os_release_parses_quotes_and_ignores_comments(tmp_path) -> None:
    release = tmp_path / "os-release"
    release.write_text(
        '# komentar\nID=cachyos\nID_LIKE="arch"\nPRETTY_NAME="CachyOS Linux"\n',
        encoding="utf-8",
    )
    parsed = doctor.read_os_release(release)
    assert parsed["ID"] == "cachyos"
    assert parsed["ID_LIKE"] == "arch"
    assert parsed["PRETTY_NAME"] == "CachyOS Linux"


def test_distro_family_and_package_hints() -> None:
    assert doctor.distro_family({"ID": "cachyos", "ID_LIKE": "arch"}) == "arch"
    assert doctor.distro_family({"ID": "ubuntu", "ID_LIKE": "debian"}) == "debian"
    assert doctor.distro_family({"ID": "fedora"}) == "fedora"
    assert doctor.distro_family({"ID": "opensuse-tumbleweed", "ID_LIKE": "suse"}) == "suse"
    assert doctor.distro_family({"ID": "gentoo"}) == "other"

    arch = doctor.package_hint("window", {"ID": "cachyos", "ID_LIKE": "arch"})
    assert "pacman" in arch and "webkit2gtk-4.1" in arch and "python-gobject" in arch
    debian = doctor.package_hint("window", {"ID": "ubuntu", "ID_LIKE": "debian"})
    assert "apt install" in debian and "gir1.2-webkit2-4.1" in debian
    fedora = doctor.package_hint("grim", {"ID": "fedora"})
    assert "dnf install grim" in fedora
    generic = doctor.package_hint("grim", {"ID": "gentoo"})
    assert "grim" in generic


def _script(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@posix_stub
def test_probe_webkit_python_accepts_reported_version(tmp_path) -> None:
    helper = _script(tmp_path / "helper.py", "print('WebKitGTK 2.54.5')\n")
    python = _script(
        tmp_path / "python",
        f"#!/bin/sh\nexec {sys.executable} {helper} --check\n",
    )
    assert doctor.probe_webkit_python(str(python), helper) == "WebKitGTK 2.54.5"


@posix_stub
def test_probe_webkit_python_rejects_failures(tmp_path) -> None:
    helper = _script(tmp_path / "helper.py", "print('no')\n")
    failing = _script(tmp_path / "python", "#!/bin/sh\nexit 3\n")
    assert doctor.probe_webkit_python(str(failing), helper) is None
    assert doctor.probe_webkit_python(str(tmp_path / "missing"), helper) is None
    assert doctor.probe_webkit_python(str(failing), tmp_path / "no-helper.py") is None


@posix_stub
def test_find_webkit_python_uses_first_working_candidate(monkeypatch, tmp_path) -> None:
    helper = _script(tmp_path / "window_helper.py", "print('WebKitGTK 2.54.5')\n")
    good = _script(tmp_path / "python-good", "#!/bin/sh\nexit 0\n")
    monkeypatch.setattr(doctor, "window_helper_path", lambda: helper)
    monkeypatch.setattr(doctor, "system_python_candidates", lambda: ["/missing", str(good)])
    found = doctor.find_webkit_python()
    assert found is not None
    python, script, detail = found
    assert python == str(good)
    assert script == helper
    assert detail


def test_system_python_candidates_prefers_override(monkeypatch, tmp_path) -> None:
    fake = _script(tmp_path / "mypython", "#!/bin/sh\nexit 0\n")
    monkeypatch.setenv("WUWA_WINDOW_PYTHON", str(fake))
    candidates = doctor.system_python_candidates()
    assert candidates[0] == str(fake)


def test_render_report_marks_failures_and_warnings() -> None:
    checks = [
        doctor.Check("Aset", "ok", "lengkap"),
        doctor.Check("Capture", "warn", "opsional"),
        doctor.Check("Sesi", "fail", "tidak ada display"),
    ]
    rendered = doctor.render_report(checks, header="Astral Atlas test")
    assert "[ OK ] Aset" in rendered
    assert "[WARN] Capture" in rendered
    assert "[FAIL] Sesi" in rendered
    assert "perlu diperbaiki" in rendered


def test_run_doctor_returns_one_on_failure_and_zero_on_warning(monkeypatch) -> None:
    import io

    monkeypatch.setattr(
        doctor,
        "collect_checks",
        lambda: [doctor.Check("Capture", "warn", "cadangan browser")],
    )
    output = io.StringIO()
    assert doctor.run_doctor(output) == 0
    assert "Bisa dijalankan" in output.getvalue()

    monkeypatch.setattr(
        doctor,
        "collect_checks",
        lambda: [doctor.Check("Aset", "fail", "hilang")],
    )
    output = io.StringIO()
    assert doctor.run_doctor(output) == 1
    assert "perlu diperbaiki" in output.getvalue()


@posix_stub
def test_probe_webkit_python_sanitizes_frozen_library_path(monkeypatch, tmp_path) -> None:
    helper = _script(
        tmp_path / "helper.py",
        "import os, sys\n"
        "assert os.environ.get('LD_LIBRARY_PATH') == '/custom/lib', os.environ.get('LD_LIBRARY_PATH')\n"
        "print('WebKitGTK 2.54.5')\n",
    )
    python = _script(
        tmp_path / "python",
        f"#!/bin/sh\nexec {sys.executable} {helper} --check\n",
    )
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "_internal"), raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", f"{tmp_path / '_internal'}:/custom/lib")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/custom/lib")
    assert doctor.probe_webkit_python(str(python), helper) == "WebKitGTK 2.54.5"


def test_hotkey_check_reports_evdev_and_fallbacks(monkeypatch) -> None:
    monkeypatch.setattr(doctor.sys, "platform", "linux")
    monkeypatch.setattr(doctor, "_check_session", lambda: doctor.Check("Sesi", "ok", ""))
    from tracker import hotkeys

    monkeypatch.setattr(hotkeys, "evdev_device_paths", lambda: ["/dev/input/event0"])
    monkeypatch.setattr(hotkeys, "_x11_session", lambda: False)
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    check = doctor._check_hotkeys()
    assert check.status == "ok"
    assert "evdev pasif" in check.detail
    assert "portal GlobalShortcuts" in check.detail

    monkeypatch.setattr(hotkeys, "evdev_device_paths", lambda: [])
    check = doctor._check_hotkeys()
    assert check.status == "warn"
    assert "portal GlobalShortcuts" in check.detail

    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    check = doctor._check_hotkeys()
    assert check.status == "warn"
    assert "hotkey di dalam aplikasi" in check.detail


def test_hotkey_check_reports_windows_raw_input(monkeypatch) -> None:
    monkeypatch.setattr(doctor.sys, "platform", "win32")
    check = doctor._check_hotkeys()
    assert check.status == "ok"
    assert "Raw Input" in check.detail


def test_detection_check_reports_hyprland_x11_windows_and_wayland_fallback(monkeypatch) -> None:
    from tracker import overlay

    monkeypatch.setattr(overlay, "platform_monitor_source", lambda: "Hyprland")
    monkeypatch.setattr(overlay, "platform_monitors", lambda: [{"name": "eDP-1"}])
    check = doctor._check_detection()
    assert check.status == "ok" and "Hyprland" in check.detail

    monkeypatch.setattr(overlay, "platform_monitor_source", lambda: "X11 XRandR")
    check = doctor._check_detection()
    assert check.status == "ok" and "EWMH" in check.detail

    monkeypatch.setattr(overlay, "platform_monitor_source", lambda: "Win32 EnumDisplayMonitors")
    check = doctor._check_detection()
    assert check.status == "ok" and "EnumWindows" in check.detail

    monkeypatch.setattr(overlay, "platform_monitor_source", lambda: "X11 XRandR")
    monkeypatch.setattr(overlay, "platform_monitors", lambda: [])
    check = doctor._check_detection()
    assert check.status == "warn" and "xrandr" in check.detail

    monkeypatch.setattr(overlay, "platform_monitor_source", lambda: "none")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    check = doctor._check_detection()
    assert check.status == "warn" and "default compositor" in check.detail
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    check = doctor._check_detection()
    assert check.status == "warn" and "default" in check.detail


def test_window_and_browser_checks_are_platform_aware(monkeypatch) -> None:
    monkeypatch.setattr(doctor.sys, "platform", "win32")
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: object())
    check = doctor._check_window()
    assert check.status == "ok" and "WebView2" in check.detail
    check = doctor._check_browser()
    assert check.status == "ok" and "webbrowser" in check.detail

    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: None)
    check = doctor._check_window()
    assert check.status == "warn" and "pywebview" in check.detail
