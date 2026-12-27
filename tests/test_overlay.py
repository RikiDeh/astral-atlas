"""Tests for the optional overlay window helpers."""

from __future__ import annotations

import json
import subprocess

from tracker import overlay


def test_overlay_position_sits_in_the_top_right() -> None:
    rect = overlay.Rect(x=0, y=0, width=1920, height=1080)
    assert overlay.overlay_position(rect) == (
        1920 - overlay.OVERLAY_WIDTH - overlay.OVERLAY_MARGIN, overlay.OVERLAY_MARGIN
    )
    # Second monitor to the right of the first.
    rect = overlay.Rect(x=2560, y=0, width=1920, height=1080)
    assert overlay.overlay_position(rect) == (
        2560 + 1920 - overlay.OVERLAY_WIDTH - overlay.OVERLAY_MARGIN, overlay.OVERLAY_MARGIN
    )


def test_overlay_position_stays_inside_a_tiny_monitor() -> None:
    rect = overlay.Rect(x=100, y=50, width=200, height=120)
    x, y = overlay.overlay_position(rect)
    assert x == 100
    assert y == 74


def test_monitor_rect_prefers_the_named_then_the_focused_monitor(monkeypatch) -> None:
    monitors = [
        {"name": "eDP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "focused": False},
        {"name": "HDMI-A-1", "x": 1920, "y": 0, "width": 2560, "height": 1440, "focused": True},
    ]
    monkeypatch.setattr(overlay, "hyprland_monitors", lambda: monitors)
    assert overlay.monitor_rect("eDP-1") == overlay.Rect(0, 0, 1920, 1080)
    assert overlay.monitor_rect("HDMI-A-1") == overlay.Rect(1920, 0, 2560, 1440)
    # Unknown name -> the focused monitor.
    assert overlay.monitor_rect("DP-9") == overlay.Rect(1920, 0, 2560, 1440)
    assert overlay.monitor_rect(None) == overlay.Rect(1920, 0, 2560, 1440)


def test_monitor_rect_is_none_without_any_backend(monkeypatch) -> None:
    monkeypatch.setattr(overlay, "platform_monitors", lambda: [])
    assert overlay.monitor_rect() is None
    assert overlay.monitor_name() is None


def test_platform_monitors_orders_hyprland_then_win32_then_x11(monkeypatch) -> None:
    monkeypatch.setattr(overlay, "hyprland_monitors", lambda: [{"name": "HYPR"}])
    assert overlay.platform_monitors() == [{"name": "HYPR"}]
    assert overlay.platform_monitor_source() == "Hyprland"

    monkeypatch.setattr(overlay, "hyprland_monitors", lambda: [])
    monkeypatch.setattr(overlay.sys, "platform", "win32")
    monkeypatch.setattr(overlay, "_windows_monitors", lambda: [{"name": "WIN"}])
    assert overlay.platform_monitors() == [{"name": "WIN"}]
    assert overlay.platform_monitor_source() == "Win32 EnumDisplayMonitors"

    monkeypatch.setattr(overlay.sys, "platform", "linux")
    monkeypatch.setattr(overlay, "_x11_session", lambda: True)
    monkeypatch.setattr(overlay, "_x11_monitors", lambda: [{"name": "X11"}])
    assert overlay.platform_monitors() == [{"name": "X11"}]
    assert overlay.platform_monitor_source() == "X11 XRandR"

    monkeypatch.setattr(overlay, "_x11_session", lambda: False)
    monkeypatch.setattr(overlay.sys, "platform", "linux")
    assert overlay.platform_monitors() == []
    assert overlay.platform_monitor_source() == "none"


def test_monitor_rect_and_name_use_platform_monitors(monkeypatch) -> None:
    monitors = [
        {"name": "eDP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "focused": False},
        {"name": "HDMI-A-1", "x": 1920, "y": 0, "width": 2560, "height": 1440, "focused": True},
    ]
    monkeypatch.setattr(overlay, "platform_monitors", lambda: monitors)
    assert overlay.monitor_rect("HDMI-A-1") == overlay.Rect(1920, 0, 2560, 1440)
    assert overlay.monitor_name("eDP-1") == "eDP-1"
    assert overlay.monitor_rect(None) == overlay.Rect(1920, 0, 2560, 1440)
    assert overlay.monitor_name(None) == "HDMI-A-1"


def test_place_on_hyprland_uses_the_lua_move_dispatcher(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    monkeypatch.setattr(
        overlay,
        "_hyprctl",
        lambda args, timeout=2.0: json.dumps(
            [{"address": "0xabc", "title": overlay.OVERLAY_TITLE}]
        )
        if args[:2] == ["clients", "-j"]
        else None,
    )
    monkeypatch.setattr(overlay.subprocess, "run", fake_run)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay.shutil, "which", lambda name: "/usr/bin/hyprctl")
    assert overlay.place_on_hyprland(4120, 24) is True
    assert calls[0][1] == "repl"
    assert "hl.dsp.window.move" in calls[0][2]
    assert "x=4120" in calls[0][2] and "y=24" in calls[0][2]


def test_place_on_hyprland_falls_back_to_movewindowpixel(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        if command[1] == "repl":
            return subprocess.CompletedProcess(command, 7, stdout="", stderr="error")
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    monkeypatch.setattr(
        overlay,
        "_hyprctl",
        lambda args, timeout=2.0: json.dumps(
            [{"address": "0xabc", "title": overlay.OVERLAY_TITLE}]
        )
        if args[:2] == ["clients", "-j"]
        else None,
    )
    monkeypatch.setattr(overlay.subprocess, "run", fake_run)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay.shutil, "which", lambda name: "/usr/bin/hyprctl")
    assert overlay.place_on_hyprland(100, 20) is True
    assert calls[-1][1:] == ["dispatch", "movewindowpixel", "exact 100 20,address:0xabc"]


def test_place_on_hyprland_is_a_noop_off_hyprland(monkeypatch) -> None:
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    assert overlay.place_on_hyprland(10, 20) is False


def test_pin_on_hyprland_uses_the_lua_dispatcher(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        if command[1:3] == ["clients", "-j"]:
            return subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps(
                    [{"address": "0xabc", "title": overlay.OVERLAY_TITLE}]
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    monkeypatch.setattr(overlay, "_hyprctl", lambda args, timeout=2.0: json.dumps([{"address": "0xabc", "title": overlay.OVERLAY_TITLE}]) if args[:2] == ["clients", "-j"] else None)
    monkeypatch.setattr(overlay.subprocess, "run", fake_run)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay.shutil, "which", lambda name: "/usr/bin/hyprctl")
    assert overlay.pin_on_hyprland() is True
    assert calls and calls[0][1] == "repl"
    assert "hl.dsp.window.pin" in calls[0][2]
    assert "0xabc" in calls[0][2]


def test_pin_on_hyprland_falls_back_to_the_dispatch_command(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        if command[1] == "repl":
            return subprocess.CompletedProcess(
                command, 7, stdout="", stderr="error: lua syntax"
            )
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    monkeypatch.setattr(
        overlay,
        "_hyprctl",
        lambda args, timeout=2.0: json.dumps(
            [{"address": "0xabc", "title": overlay.OVERLAY_TITLE}]
        )
        if args[:2] == ["clients", "-j"]
        else None,
    )
    monkeypatch.setattr(overlay.subprocess, "run", fake_run)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay.shutil, "which", lambda name: "/usr/bin/hyprctl")
    assert overlay.pin_on_hyprland() is True
    assert calls[-1][1:] == ["dispatch", "pin", "address:0xabc"]


def test_pin_on_hyprland_is_a_noop_off_hyprland(monkeypatch) -> None:
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    assert overlay.pin_on_hyprland() is False
    # A missing window is also just False, never an exception.
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay, "_hyprctl", lambda args, timeout=2.0: "[]")
    assert overlay.pin_on_hyprland() is False


def test_monitor_rects_returns_every_monitor(monkeypatch) -> None:
    monitors = [
        {"name": "eDP-1", "x": 0, "y": 0, "width": 1920, "height": 1080},
        {"name": "HDMI-A-1", "x": 1920, "y": 0, "width": 2560, "height": 1440},
        {"name": "bad", "x": "nope"},
    ]
    monkeypatch.setattr(overlay, "hyprland_monitors", lambda: monitors)
    assert overlay.monitor_rects() == [
        overlay.Rect(0, 0, 1920, 1080),
        overlay.Rect(1920, 0, 2560, 1440),
    ]


def test_monitor_rects_is_empty_without_monitors(monkeypatch) -> None:
    monkeypatch.setattr(overlay, "platform_monitors", lambda: [])
    assert overlay.monitor_rects() == []


def test_window_helper_defaults_match_the_overlay_constants() -> None:
    from tracker import window_helper

    assert window_helper.OVERLAY_WIDTH == overlay.OVERLAY_WIDTH
    assert window_helper.OVERLAY_HEIGHT == overlay.OVERLAY_HEIGHT
    assert window_helper.OVERLAY_TITLE == overlay.OVERLAY_TITLE


def test_move_by_on_hyprland_queries_the_current_position(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    monkeypatch.setattr(
        overlay,
        "_find_client",
        lambda title, timeout=2.0: {
            "address": "0xabc",
            "title": title,
            "at": [100, 50],
        },
    )
    monkeypatch.setattr(overlay.subprocess, "run", fake_run)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay.shutil, "which", lambda name: "/usr/bin/hyprctl")
    assert overlay.move_by_on_hyprland(12, -4) is True
    assert calls and calls[0][1] == "repl"
    assert "x=112" in calls[0][2] and "y=46" in calls[0][2]


def test_resize_on_hyprland_keeps_the_top_left_corner(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    monkeypatch.setattr(
        overlay,
        "_find_client",
        lambda title, timeout=2.0: {
            "address": "0xabc",
            "title": title,
            "at": [100, 50],
        },
    )
    monkeypatch.setattr(overlay.subprocess, "run", fake_run)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay.shutil, "which", lambda name: "/usr/bin/hyprctl")
    assert overlay.resize_on_hyprland(520, 300) is True
    lua = calls[0][2]
    assert "hl.dsp.window.resize" in lua
    assert "x=520" in lua and "y=300" in lua
    assert "hl.dsp.window.move" in lua
    assert "x=100" in lua and "y=50" in lua


def test_resize_on_hyprland_is_a_noop_off_hyprland(monkeypatch) -> None:
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    assert overlay.resize_on_hyprland(300, 300) is False


def test_configure_on_hyprland_floats_resizes_moves_and_pins(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    monkeypatch.setattr(
        overlay,
        "_find_client",
        lambda title, timeout=2.0: {
            "address": "0xabc",
            "title": title,
            "at": [2631, 21],
            "floating": False,
        },
    )
    monkeypatch.setattr(overlay.subprocess, "run", fake_run)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay.shutil, "which", lambda name: "/usr/bin/hyprctl")
    assert overlay.configure_on_hyprland(4096, 24, 360, 400) is True
    lua = calls[0][2]
    assert "hl.dsp.window.float" in lua
    assert "hl.dsp.window.resize" in lua and "x=360" in lua and "y=400" in lua
    assert "hl.dsp.window.move" in lua and "x=4096" in lua and "y=24" in lua
    assert "hl.dsp.window.pin" in lua


def test_configure_on_hyprland_does_not_trust_a_missing_window(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        if command[1] == "repl":
            return subprocess.CompletedProcess(command, 0, stdout="missing", stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="error")

    monkeypatch.setattr(
        overlay,
        "_find_client",
        lambda title, timeout=2.0: {"address": "0xabc", "title": title},
    )
    monkeypatch.setattr(overlay.subprocess, "run", fake_run)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay.shutil, "which", lambda name: "/usr/bin/hyprctl")
    assert overlay.configure_on_hyprland(4096, 24, 360, 400) is False
    # The Lua "missing" answer is not success, so the legacy fallbacks run.
    assert any(call[1] == "dispatch" for call in calls)


def test_place_on_hyprland_retries_when_the_window_is_not_registered(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        if command[1] == "repl":
            return subprocess.CompletedProcess(command, 0, stdout="missing", stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="unknown address")

    monkeypatch.setattr(
        overlay,
        "_find_client",
        lambda title, timeout=2.0: {"address": "0xabc", "title": title},
    )
    monkeypatch.setattr(overlay.subprocess, "run", fake_run)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(overlay.shutil, "which", lambda name: "/usr/bin/hyprctl")
    assert overlay.place_on_hyprland(4096, 24) is False
    assert len(calls) == 2
