"""Tests for zero-config Hyprland runtime hotkeys (no config edits)."""

from __future__ import annotations

import json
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
        assert PathLike.args_startswith_hyprctl(args)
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


class PathLike:
    @staticmethod
    def args_startswith_hyprctl(args) -> bool:
        return len(args) >= 2 and str(args[0]).endswith("hyprctl")


def _setup(monkeypatch, binds=None, eval_ok=True, which=None):
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    names = {"hyprctl", "curl"} if which is None else which
    monkeypatch.setattr(
        hotkeys.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in names else None,
    )
    return FakeHyprctl(binds=binds, eval_ok=eval_ok)


def test_parse_spec_reads_hyprland_mod_masks() -> None:
    assert hotkeys.parse_spec("ALT + Q") == (8, "Q")
    assert hotkeys.parse_spec("SUPER + SHIFT + m") == (65, "M")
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


def test_start_registers_lua_binds_without_config_edits(monkeypatch) -> None:
    fake = _setup(monkeypatch)
    manager = hotkeys.HotkeyManager(port=17500, runner=fake)
    bindings = manager.start()

    assert [binding["action"] for binding in bindings] == list(hotkeys.ACTIONS)
    assert all(binding["registered"] for binding in bindings)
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
    manager.stop()
    unbinds = [call for call in fake.calls if call[0] == "eval"]
    assert len(unbinds) == len(hotkeys.ACTIONS)
    assert all("hl.unbind(" in call[1] for call in unbinds)
    assert manager.bindings() == []


def test_start_skips_foreign_binds_and_refreshes_stale_ones(monkeypatch) -> None:
    binds = [
        {"key": "Q", "modmask": 8, "description": "my own shortcut"},
        {"key": "M", "modmask": 8, "description": "Astral Atlas: toggle-overlay"},
    ]
    fake = _setup(monkeypatch, binds=binds)
    manager = hotkeys.HotkeyManager(port=17500, runner=fake)
    result = {item["action"]: item for item in manager.start()}

    assert result[hotkeys.QUICK_MARK]["registered"] is False
    assert "already bound" in result[hotkeys.QUICK_MARK]["note"]
    # Stale bind from a crashed run is removed before being re-added.
    assert result[hotkeys.TOGGLE_OVERLAY]["registered"] is True
    assert result[hotkeys.TOGGLE_CLICK_THROUGH]["registered"] is True
    evaluations = [call[1] for call in fake.calls if call[0] == "eval"]
    assert any("hl.unbind" in code and "ALT + M" in code for code in evaluations)
    assert not any("hl.unbind" in code and "ALT + Q" in code for code in evaluations)


def test_start_falls_back_to_keyword_bindn_on_old_hyprland(monkeypatch) -> None:
    fake = _setup(monkeypatch, eval_ok=False)
    manager = hotkeys.HotkeyManager(port=17500, keys={hotkeys.QUICK_MARK: "ALT + Q"}, runner=fake)
    bindings = manager.start()

    assert bindings == [
        {
            "action": hotkeys.QUICK_MARK,
            "key": "ALT + Q",
            "registered": True,
            "note": "",
        }
    ]
    keywords = [call for call in fake.calls if call[0] == "keyword"]
    assert keywords[0][1:] == ["bindn", "ALT, Q, exec, " + hotkeys.notifier_command(hotkeys.QUICK_MARK, 17500)]

    fake.calls.clear()
    manager.stop()
    assert [call[1:] for call in fake.calls if call[0] == "keyword"] == [
        ["unbind", "ALT, Q"]
    ]


def test_start_without_hyprland_or_notifier_registers_nothing(monkeypatch) -> None:
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    fake = _setup(monkeypatch, which=set())
    manager = hotkeys.HotkeyManager(port=17500, runner=fake)
    assert manager.start() == []
    assert fake.calls == []

    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    fake = _setup(monkeypatch, binds=[], which={"hyprctl"})
    manager = hotkeys.HotkeyManager(port=17500, runner=fake)
    bindings = manager.start()
    assert all(binding["registered"] is False for binding in bindings)
    assert all("curl or python3" in binding["note"] for binding in bindings)


@pytest.mark.parametrize("action", hotkeys.ACTIONS)
def test_actions_are_valid_url_segments(action: str) -> None:
    assert action.replace("-", "").isalnum()
