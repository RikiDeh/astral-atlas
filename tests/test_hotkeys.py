"""Tests for zero-config cross-platform global hotkey backends."""

from __future__ import annotations

import json
import struct
import subprocess

import pytest

from tracker import hotkeys


class FakeHyprctl:
    """Stand-in for ``subprocess.run`` that records hyprctl calls."""

    def __init__(self, binds: list[dict] | None = None, eval_ok: bool = True) -> None:
        self.binds = binds if binds is not None else []
        self.eval_ok = eval_ok
        self.calls: list[list[str]] = []

    def __call__(self, args, **kwargs):
        assert str(args[0]).endswith("hyprctl")
        self.calls.append(list(args[1:]))
        command = args[1]
        if command == "binds":
            return subprocess.CompletedProcess(args, 0, json.dumps(self.binds), "")
        if command == "eval":
            if not self.eval_ok:
                return subprocess.CompletedProcess(args, 1, "", "unknown request")
            return subprocess.CompletedProcess(args, 0, "ok\n", "")
        if command == "keyword":
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "unknown")


def _hypr_setup(monkeypatch, binds=None, eval_ok=True, which=None):
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    names = {"hyprctl", "curl"} if which is None else which
    monkeypatch.setattr(
        hotkeys.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in names else None,
    )
    return FakeHyprctl(binds=binds, eval_ok=eval_ok)


def test_parse_spec_reads_shared_mod_masks() -> None:
    assert hotkeys.parse_spec("ALT + Q") == (hotkeys.ALT, "Q")
    assert hotkeys.parse_spec("SUPER + SHIFT + m") == (
        hotkeys.SUPER | hotkeys.SHIFT,
        "M",
    )
    assert hotkeys.parse_spec("Q") == (0, "Q")
    assert hotkeys.parse_spec("HYPER + Q") is None
    assert hotkeys.parse_spec("   ") is None


def test_notifier_prefers_curl_then_python(monkeypatch) -> None:
    monkeypatch.setattr(hotkeys.shutil, "which", lambda name: "/usr/bin/curl" if name == "curl" else None)
    command = hotkeys.notifier_command(hotkeys.QUICK_MARK, 17500)
    assert command is not None
    assert "/usr/bin/curl" in command
    assert "http://127.0.0.1:17500/api/hotkey/quick-mark" in command

    monkeypatch.setattr(
        hotkeys.shutil,
        "which",
        lambda name: "/usr/bin/python3" if name == "python3" else None,
    )
    command = hotkeys.notifier_command(hotkeys.TOGGLE_OVERLAY, 17500)
    assert command is not None
    assert "/usr/bin/python3 -c" in command
    assert "toggle-overlay" in command

    monkeypatch.setattr(hotkeys.shutil, "which", lambda name: None)
    assert hotkeys.notifier_command(hotkeys.QUICK_MARK, 17500) is None


def test_hyprland_backend_registers_lua_binds_without_config_edits(monkeypatch) -> None:
    fake = _hypr_setup(monkeypatch)
    backend = hotkeys.HyprlandBackend(port=17500, runner=fake)
    bindings = backend.start(dict(hotkeys.DEFAULT_KEYS), lambda action: None)

    assert [binding.action for binding in bindings] == list(hotkeys.ACTIONS)
    assert all(binding.registered for binding in bindings)
    eval_calls = [call for call in fake.calls if call[0] == "eval"]
    assert len(eval_calls) == len(hotkeys.ACTIONS)
    for action, spec, call in zip(
        hotkeys.ACTIONS, hotkeys.DEFAULT_KEYS.values(), eval_calls, strict=True
    ):
        assert "hl.bind(" in call[1]
        assert spec in call[1]
        assert "non_consuming = true" in call[1]
        assert f"Astral Atlas: {action}" in call[1]
        assert f"/api/hotkey/{action}" in call[1]
    assert not any(call[0] == "keyword" for call in fake.calls)

    fake.calls.clear()
    backend.stop()
    unbinds = [call for call in fake.calls if call[0] == "eval"]
    assert len(unbinds) == len(hotkeys.ACTIONS)
    assert all("hl.unbind(" in call[1] for call in unbinds)


def test_hyprland_backend_skips_foreign_binds_and_refreshes_stale_ones(monkeypatch) -> None:
    binds = [
        {"key": "Q", "modmask": 8, "description": "my own shortcut"},
        {"key": "M", "modmask": 8, "description": "Astral Atlas: toggle-overlay"},
    ]
    fake = _hypr_setup(monkeypatch, binds=binds)
    backend = hotkeys.HyprlandBackend(port=17500, runner=fake)
    result = {binding.action: binding for binding in backend.start(dict(hotkeys.DEFAULT_KEYS), lambda a: None)}

    assert result[hotkeys.QUICK_MARK].registered is False
    assert "already bound" in result[hotkeys.QUICK_MARK].note
    assert result[hotkeys.TOGGLE_OVERLAY].registered is True
    assert result[hotkeys.TOGGLE_CLICK_THROUGH].registered is True
    evaluations = [call[1] for call in fake.calls if call[0] == "eval"]
    assert any("hl.unbind" in code and "ALT + M" in code for code in evaluations)
    assert not any("hl.unbind" in code and "ALT + Q" in code for code in evaluations)


def test_hyprland_backend_falls_back_to_keyword_bindn(monkeypatch) -> None:
    fake = _hypr_setup(monkeypatch, eval_ok=False)
    backend = hotkeys.HyprlandBackend(port=17500, runner=fake)
    bindings = backend.start({hotkeys.QUICK_MARK: "ALT + Q"}, lambda a: None)

    assert bindings[0].registered is True
    keywords = [call for call in fake.calls if call[0] == "keyword"]
    assert keywords[0][1:] == [
        "bindn",
        "ALT, Q, exec, " + hotkeys.notifier_command(hotkeys.QUICK_MARK, 17500),
    ]
    fake.calls.clear()
    backend.stop()
    assert [call[1:] for call in fake.calls if call[0] == "keyword"] == [
        ["unbind", "ALT, Q"]
    ]


def _evdev_event(code: int, value: int) -> bytes:
    return struct.pack("@llHHi", 0, 0, hotkeys.EV_KEY, code, value)


def test_evdev_backend_triggers_action_with_modifier_state() -> None:
    backend = hotkeys.EvdevBackend()
    actions: list[str] = []
    backend._actions = hotkeys._action_map(
        {"quick-mark": "ALT + Q", "toggle-overlay": "ALT + M"}, hotkeys.EVDEV_KEYS
    )
    backend._trigger = actions.append
    backend._pressed_mods[0] = set()
    backend._pressed_modifiers[0] = set()

    # ALT down, Q press/release, ALT up: triggers once.
    backend._consume(
        0,
        _evdev_event(56, 1) + _evdev_event(16, 1) + _evdev_event(16, 0) + _evdev_event(56, 0),
    )
    assert actions == ["quick-mark"]
    # Q without ALT does not trigger.
    backend._consume(0, _evdev_event(16, 1) + _evdev_event(16, 0))
    assert actions == ["quick-mark"]
    # ALT + M triggers the second action.
    backend._consume(0, _evdev_event(56, 1) + _evdev_event(50, 1))
    assert actions == ["quick-mark", "toggle-overlay"]
    # Split structs across reads still decode.
    payload = _evdev_event(50, 0) + _evdev_event(56, 0) + _evdev_event(56, 1) + _evdev_event(16, 1)
    backend._consume(0, payload[:7])
    backend._consume(0, payload[7:])
    assert actions == ["quick-mark", "toggle-overlay", "quick-mark"]


def test_evdev_bindings_report_unsupported_keys() -> None:
    bindings = hotkeys._bindings_for(
        {"quick-mark": "ALT + Q", "toggle-overlay": "ALT + HYPERKEY"}, hotkeys.EVDEV_KEYS
    )
    assert bindings[0].registered is True
    assert bindings[1].registered is False
    assert "not supported" in bindings[1].note


def test_x11_record_decoding_and_modifier_matching() -> None:
    event = bytearray(32)
    event[0] = 2  # KeyPress
    event[1] = 24  # keycode
    event[28:30] = (hotkeys.ALT | hotkeys.CAPS).to_bytes(2, "little")
    assert hotkeys._x11_key_from_record(bytes(event)) == (24, 8 | 2, True)
    event[0] = 3  # KeyRelease
    assert hotkeys._x11_key_from_record(bytes(event)) == (24, 10, False)
    assert hotkeys._x11_key_from_record(b"short") is None
    assert hotkeys._x11_state_matches(8 | 2, 8) is True
    assert hotkeys._x11_state_matches(8 | 16 | 2, 8) is True
    assert hotkeys._x11_state_matches(8 | 4, 8) is False
    assert hotkeys.x11_keysym_name("Q") == "q"
    assert hotkeys.x11_keysym_name("F9") == "F9"
    assert hotkeys.x11_keysym_name("ENTER") == "Return"


def test_windows_raw_input_parsing_and_vk_map() -> None:
    # 16-byte header (x64) + RAWKEYBOARD: MakeCode, Flags, Reserved, VKey.
    raw = bytearray(40)
    raw[18:20] = (0).to_bytes(2, "little")
    raw[22:24] = (0x51).to_bytes(2, "little")
    header = 16 if hotkeys.ctypes.sizeof(hotkeys.ctypes.c_void_p) == 8 else 8
    parsed = hotkeys._parse_raw_keyboard(bytes(raw))
    expected_offset_ok = header in (8, 16)
    if parsed is not None:
        assert parsed == (0x51, True)
    else:
        assert not expected_offset_ok or header == 8
    raw[header + 2 : header + 4] = (1).to_bytes(2, "little")  # RI_KEY_BREAK
    parsed = hotkeys._parse_raw_keyboard(bytes(raw))
    assert parsed == (0x51, False)
    mapping = hotkeys._action_map({"quick-mark": "ALT + Q"}, hotkeys.VK_KEYS)
    assert mapping[(0x51, hotkeys.ALT)] == "quick-mark"


class _FakeBackend(hotkeys.HotkeyBackend):
    def __init__(self, name: str, keys: dict[str, str] | None) -> None:
        self.name = name
        self._keys = keys
        self.stopped = False
        self.started = 0

    def start(self, keys, trigger):
        self.started += 1
        if self._keys is None:
            return []
        return [
            hotkeys.HotkeyBinding(action=action, key=spec, registered=True)
            for action, spec in keys.items()
        ]

    def stop(self) -> None:
        self.stopped = True


def test_manager_falls_back_to_next_backend_and_reports_status() -> None:
    first = _FakeBackend("evdev", None)
    second = _FakeBackend("portal", {})
    manager = hotkeys.HotkeyManager(
        port=1,
        keys={"quick-mark": "ALT + Q"},
        trigger=lambda action: None,
        backends=[first, second],
    )
    status = manager.start()
    assert status["available"] is True
    assert status["backend"] == "portal"
    assert status["keys"] == {"quick-mark": "ALT + Q"}
    assert status["bindings"][0]["registered"] is True
    assert first.stopped is True
    assert second.started == 1

    status = manager.start()  # restarts cleanly
    assert second.stopped is True
    assert second.started == 2

    manager.stop()
    assert manager.status()["available"] is False
    assert manager.status()["backend"] == "none"


def test_manager_reports_when_no_backend_is_available() -> None:
    manager = hotkeys.HotkeyManager(port=1, backends=[_FakeBackend("evdev", None)])
    status = manager.start()
    assert status["available"] is False
    assert status["bindings"] == []
    assert "no global hotkey backend available" in status["notes"]


def test_manager_dispatches_in_process_actions_and_changes_keys() -> None:
    actions: list[str] = []
    backend = _FakeBackend("fake", {})
    manager = hotkeys.HotkeyManager(
        port=1,
        keys={"quick-mark": "ALT + Q"},
        trigger=actions.append,
        backends=[backend],
    )
    manager.start()
    # Simulate a backend firing through the manager callback.
    manager._dispatch("quick-mark")
    assert actions == ["quick-mark"]

    status = manager.set_keys({"quick-mark": "CTRL + F9"})
    assert status["keys"] == {"quick-mark": "CTRL + F9"}
    assert backend.started == 2


def test_portal_app_id_can_be_overridden(monkeypatch) -> None:
    monkeypatch.delenv("ASTRAL_APP_ID", raising=False)
    assert hotkeys.portal_app_id() == "astral-atlas"
    monkeypatch.setenv("ASTRAL_APP_ID", "com.example.Astral")
    assert hotkeys.portal_app_id() == "com.example.Astral"


@pytest.mark.parametrize("action", hotkeys.ACTIONS)
def test_actions_are_valid_url_segments(action: str) -> None:
    assert action.replace("-", "").isalnum()


def test_x11_grab_plan_and_windows_register_plan_skip_unsupported_keys() -> None:
    grab = hotkeys.x11_grab_plan(
        {"quick-mark": "ALT + Q", "toggle-overlay": "ALT + HYPERKEY", "bad": "?? +"},
        {"Q": 24},
    )
    assert grab == [("quick-mark", "ALT + Q", 24, hotkeys.ALT)]

    register = hotkeys.win_register_plan(
        {"quick-mark": "ALT + Q", "toggle-overlay": "CTRL + SHIFT + F9", "nope": "ALT + HYPERKEY"}
    )
    assert register == [
        ("quick-mark", "ALT + Q", 0x0001, 0x51),
        ("toggle-overlay", "CTRL + SHIFT + F9", 0x0002 | 0x0004, 0x78),
    ]


def test_windows_fallback_backend_is_inert_off_windows() -> None:
    backend = hotkeys.RegisterHotKeyBackend()
    # Force the non-Windows branch even when the suite runs on Windows, where
    # RegisterHotKey would really reserve the keys.
    original = hotkeys.sys.platform
    try:
        hotkeys.sys.platform = "linux"
        assert backend.start(dict(hotkeys.DEFAULT_KEYS), lambda action: None) == []
        backend.stop()
        # The Windows chain prefers passive Raw Input and falls back to RegisterHotKey.
        hotkeys.sys.platform = "win32"
        chain = hotkeys.default_backends(17500)
    finally:
        hotkeys.sys.platform = original
    assert [backend.name for backend in chain] == ["rawinput", "registerhotkey"]


def test_default_backend_chain_prefers_passive_evdev_on_wayland(monkeypatch) -> None:
    monkeypatch.setattr(hotkeys.sys, "platform", "linux")
    monkeypatch.setattr(hotkeys, "_x11_session", lambda: False)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    names = [backend.name for backend in hotkeys.default_backends(17500)]
    assert names == ["evdev", "hyprland", "portal"]


def test_default_backend_chain_on_x11_includes_xrecord_and_xgrab(monkeypatch) -> None:
    monkeypatch.setattr(hotkeys.sys, "platform", "linux")
    monkeypatch.setattr(hotkeys, "_x11_session", lambda: True)
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    names = [backend.name for backend in hotkeys.default_backends(17500)]
    assert names == ["evdev", "xrecord", "xgrabb"]
