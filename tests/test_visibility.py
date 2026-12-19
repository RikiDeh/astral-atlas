"""Tests for the "is the game window on screen?" gate."""

from __future__ import annotations

import json

import pytest

from tracker import visibility as vis


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    """Each test starts (and ends) with an empty visibility cache."""
    monkeypatch.delenv(vis.GAME_CLASSES_ENV, raising=False)
    vis.clear_cache()
    yield
    vis.clear_cache()


def _hyprctl_stub(monitors, clients):
    def fake(args, timeout=vis.QUERY_TIMEOUT):
        if args == ["monitors"]:
            return monitors
        if args == ["clients"]:
            return clients
        return None

    return fake


def test_game_on_the_active_workspace_is_visible(monkeypatch) -> None:
    monkeypatch.setattr(
        vis,
        "_hyprctl",
        _hyprctl_stub(
            monitors=[{"id": 1, "activeWorkspace": {"id": 3}, "focused": True}],
            clients=[
                {"class": "kitty", "workspace": {"id": 1}, "monitor": 1, "mapped": True},
                {
                    "class": "steam_app_3513350",
                    "workspace": {"id": 3},
                    "monitor": 1,
                    "mapped": True,
                    "hidden": False,
                },
            ],
        ),
    )
    result = vis.game_visible()
    assert result.visible is True
    assert bool(result) is True


def test_game_on_another_workspace_is_hidden(monkeypatch) -> None:
    monkeypatch.setattr(
        vis,
        "_hyprctl",
        _hyprctl_stub(
            monitors=[{"id": 1, "activeWorkspace": {"id": 2}, "focused": True}],
            clients=[
                {"class": "firefox", "workspace": {"id": 2}, "monitor": 1, "mapped": True},
                {
                    "class": "steam_app_3513350",
                    "workspace": {"id": 1},
                    "monitor": 1,
                    "mapped": True,
                },
            ],
        ),
    )
    result = vis.game_visible()
    assert result.visible is False
    assert bool(result) is False


def test_game_on_a_second_monitor_stays_visible(monkeypatch) -> None:
    """Two monitors: each has its own active workspace."""
    monkeypatch.setattr(
        vis,
        "_hyprctl",
        _hyprctl_stub(
            monitors=[
                {"id": 0, "activeWorkspace": {"id": 1}},
                {"id": 1, "activeWorkspace": {"id": 4}},
            ],
            clients=[
                {"class": "steam_app_3513350", "workspace": {"id": 4}, "monitor": 1},
            ],
        ),
    )
    assert vis.game_visible().visible is True


def test_hidden_or_unmapped_game_window_is_not_visible(monkeypatch) -> None:
    monkeypatch.setattr(
        vis,
        "_hyprctl",
        _hyprctl_stub(
            monitors=[{"id": 1, "activeWorkspace": {"id": 3}}],
            clients=[
                {
                    "class": "steam_app_3513350",
                    "workspace": {"id": 3},
                    "monitor": 1,
                    "mapped": True,
                    "hidden": True,
                }
            ],
        ),
    )
    assert vis.game_visible().visible is False


def test_unknown_when_hyprctl_is_missing(monkeypatch) -> None:
    monkeypatch.setattr(vis, "_hyprctl", lambda *a, **k: None)
    result = vis.game_visible()
    # Unknown must not block capture.
    assert result.visible is None
    assert bool(result) is True


def test_game_visible_parses_real_hyprctl_shape(monkeypatch) -> None:
    """The JSON shape hyprctl really emits (nested workspace dict)."""
    payload = json.loads(
        '[{"id": 1, "activeWorkspace": {"id": 3}, "focused": true}]'
    )
    clients = json.loads(
        '[{"class": "steam_app_3513350", "workspace": {"id": 3}, "monitor": 1, '
        '"mapped": true, "hidden": false}]'
    )
    monkeypatch.setattr(vis, "_hyprctl", _hyprctl_stub(payload, clients))
    assert vis.game_visible().visible is True


def test_monitor_name_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(
        vis,
        "_hyprctl",
        _hyprctl_stub(
            monitors=[
                {"id": 0, "name": "eDP-1", "activeWorkspace": {"id": 1}},
                {"id": 1, "name": "HDMI-A-1", "activeWorkspace": {"id": 3}},
            ],
            clients=[
                {"class": "steam_app_3513350", "workspace": {"id": 3}, "monitor": 1},
            ],
        ),
    )
    result = vis.game_visible()
    assert result.visible is True
    assert result.monitor == "HDMI-A-1"


def test_visibility_query_is_cached(monkeypatch) -> None:
    calls = {"n": 0}

    def counting(args, timeout=vis.QUERY_TIMEOUT):
        calls["n"] += 1
        if args == ["monitors"]:
            return [{"id": 1, "name": "HDMI-A-1", "activeWorkspace": {"id": 3}}]
        return [{"class": "steam_app_3513350", "workspace": {"id": 3}, "monitor": 1}]

    monkeypatch.setattr(vis, "_hyprctl", counting)
    assert vis.game_visible().visible is True
    first = calls["n"]
    for _ in range(5):
        vis.game_visible()
    # Cached: no further hyprctl spawns inside the cache window.
    assert calls["n"] == first
    # Bypassing the cache queries again.
    vis.game_visible(use_cache=False)
    assert calls["n"] > first


def test_game_classes_env_override(monkeypatch) -> None:
    monkeypatch.setenv(vis.GAME_CLASSES_ENV, " MyGame, Other ")
    assert vis.resolve_game_classes() == ("mygame", "other")
    # An explicit flag wins over the environment.
    assert vis.resolve_game_classes("cli-class") == ("cli-class",)
    # Blank input falls back to the built-in defaults.
    assert vis.parse_game_classes(" , ") == vis.DEFAULT_GAME_CLASSES


def test_custom_game_class_env_is_used_by_visibility(monkeypatch) -> None:
    monkeypatch.setenv(vis.GAME_CLASSES_ENV, "mygame")
    monkeypatch.setattr(
        vis,
        "_hyprctl",
        _hyprctl_stub(
            monitors=[{"id": 1, "activeWorkspace": {"id": 3}}],
            clients=[
                {"class": "MyGame", "workspace": {"id": 3}, "monitor": 1},
            ],
        ),
    )
    assert vis.game_visible().visible is True


def test_explicit_game_classes_override_env_and_cache(monkeypatch) -> None:
    monkeypatch.setenv(vis.GAME_CLASSES_ENV, "mygame")
    monkeypatch.setattr(
        vis,
        "_hyprctl",
        _hyprctl_stub(
            monitors=[{"id": 1, "activeWorkspace": {"id": 3}}],
            clients=[
                {"class": "MyGame", "workspace": {"id": 3}, "monitor": 1},
            ],
        ),
    )
    # Different class tuples must not reuse each other's cached answer.
    assert vis.game_visible(classes=("mygame",)).visible is True
    assert vis.game_visible(classes=("steam_app_",)).visible is False
