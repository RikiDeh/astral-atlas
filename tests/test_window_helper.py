"""Tests for the system-WebKitGTK window helper (no GTK needed)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

from tracker import window_helper


class FakeJSCValue:
    """Mimics the JSCValue WebKit passes to script-message handlers."""

    def __init__(self, payload: dict) -> None:
        self._json = json.dumps(payload)

    def get_js_value(self) -> FakeJSCValue:
        return self

    def to_string(self) -> str:
        return self._json


class FakeWindow:
    def __init__(self, width: int = 360, height: int = 400) -> None:
        self._size = (width, height)
        self.size_requests: list[tuple[int, int]] = []
        self.resizes: list[tuple[int, int]] = []
        self.moves: list[tuple[int, int]] = []
        self.drag_calls: list[tuple] = []

    def get_size(self) -> tuple[int, int]:
        return self._size

    def get_position(self) -> tuple[int, int]:
        return (10, 20)

    def set_size_request(self, width: int, height: int) -> None:
        self.size_requests.append((width, height))

    def resize(self, width: int, height: int) -> None:
        self.resizes.append((width, height))

    def move(self, x: int, y: int) -> None:
        self.moves.append((x, y))

    def begin_move_drag(self, button, x_root, y_root, timestamp) -> None:
        self.drag_calls.append(("move", button, x_root, y_root, timestamp))

    def begin_resize_drag(self, edge, button, x_root, y_root, timestamp) -> None:
        self.drag_calls.append(("resize", edge, button, x_root, y_root, timestamp))


def make_app(monkeypatch):
    app = window_helper.HelperApp(None, None, None, None, None, Path("/tmp"))
    window = FakeWindow()
    app.overlay_window = window
    app.overlay_title = window_helper.OVERLAY_TITLE
    events: list[dict] = []
    monkeypatch.setattr(window_helper, "emit", lambda payload: events.append(payload))
    return app, window, events


def test_script_message_resize_uses_the_absolute_size(monkeypatch) -> None:
    app, _window, _events = make_app(monkeypatch)
    resized: list[tuple[int, int]] = []
    monkeypatch.setattr(app, "_resize_overlay", lambda w, h: resized.append((w, h)))
    app._on_script_message(
        None,
        FakeJSCValue(
            {
                "action": "resize",
                "dx": 160,
                "dy": 0,
                "width": 520,
                "height": 400,
                "minWidth": 220,
                "minHeight": 160,
            }
        ),
    )
    # The page already includes the drag delta in width/height; adding dx
    # again would grow the window twice as fast as the pointer.
    assert resized == [(520, 400)]


def test_script_message_resize_falls_back_to_the_pointer_delta(monkeypatch) -> None:
    app, _window, _events = make_app(monkeypatch)
    resized: list[tuple[int, int]] = []
    monkeypatch.setattr(app, "_resize_overlay", lambda w, h: resized.append((w, h)))
    app._on_script_message(
        None,
        FakeJSCValue({"action": "resize", "dx": -40, "dy": -20}),
    )
    assert resized == [(320, 380)]


def test_script_message_move_prefers_hyprland(monkeypatch) -> None:
    app, window, _events = make_app(monkeypatch)
    moved: list[tuple[int, int]] = []
    monkeypatch.setattr(app, "_hypr_move_by", lambda dx, dy: moved.append((dx, dy)) or True)
    app._on_script_message(
        None,
        FakeJSCValue({"action": "move", "dx": 12, "dy": -4}),
    )
    assert moved == [(12, -4)]
    assert window.moves == []


def test_script_message_move_falls_back_to_gtk(monkeypatch) -> None:
    app, window, _events = make_app(monkeypatch)
    monkeypatch.setattr(app, "_hypr_move_by", lambda dx, dy: False)
    app._on_script_message(
        None,
        FakeJSCValue({"action": "move", "dx": 12, "dy": -4}),
    )
    assert window.moves == [(22, 16)]


def test_resize_overlay_clamps_and_emits_on_gtk_fallback(monkeypatch) -> None:
    app, window, events = make_app(monkeypatch)
    monkeypatch.setattr(app, "_hypr_resize", lambda width, height: False)
    assert app._resize_overlay(10, 10) is True
    assert window.size_requests == [(220, 160)]
    assert window.resizes == [(220, 160)]
    assert events[-1] == {"event": "overlay-size", "width": 220, "height": 160}


def test_resize_overlay_prefers_hyprland_without_gtk_size_request(monkeypatch) -> None:
    app, window, events = make_app(monkeypatch)
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(
        app, "_hypr_resize", lambda width, height: calls.append((width, height)) or True
    )
    assert app._resize_overlay(520, 300) is True
    assert calls == [(520, 300)]
    assert window.size_requests == []
    assert events[-1] == {"event": "overlay-size", "width": 520, "height": 300}


def test_hypr_move_queries_position_once_and_tracks_deltas(monkeypatch) -> None:
    app, _window, _events = make_app(monkeypatch)
    requests: list[list[str]] = []
    lua: list[str] = []

    def fake_hyprctl(args: list[str], timeout: float = 1.5) -> str | None:
        requests.append(list(args))
        if args[:2] == ["clients", "-j"]:
            return json.dumps(
                [
                    {
                        "address": "0xabc",
                        "pid": os.getpid(),
                        "title": window_helper.OVERLAY_TITLE,
                        "at": [100, 50],
                    }
                ]
            )
        if args[0] == "repl":
            lua.append(args[1])
            return "ok\n"
        return None

    monkeypatch.setattr(window_helper, "_hyprctl", fake_hyprctl)
    assert app._hypr_move_by(12, -4) is True
    assert app._hypr_move_by(8, 4) is True
    assert sum(1 for args in requests if args[:2] == ["clients", "-j"]) == 1
    assert "x=112" in lua[0] and "y=46" in lua[0]
    assert "x=120" in lua[1] and "y=50" in lua[1]


def test_begin_drag_handles_only_the_frame_and_the_grip(monkeypatch) -> None:
    app, window, _events = make_app(monkeypatch)
    app.Gdk = SimpleNamespace(WindowEdge=SimpleNamespace(SOUTH_EAST=7))
    app.click_through = False

    event = SimpleNamespace(
        x=350, y=390, button=1, x_root=350, y_root=390, time=1234
    )
    assert app._begin_drag(None, event) is True
    assert window.drag_calls[-1] == ("resize", 7, 1, 350, 390, 1234)

    edge_event = SimpleNamespace(
        x=3, y=200, button=1, x_root=3, y_root=200, time=1235
    )
    assert app._begin_drag(None, edge_event) is True
    assert window.drag_calls[-1] == ("move", 1, 3, 200, 1235)

    # A press on the map itself is left for WebKit (pan/zoom/buttons).
    map_event = SimpleNamespace(
        x=180, y=200, button=1, x_root=180, y_root=200, time=1236
    )
    before = len(window.drag_calls)
    assert app._begin_drag(None, map_event) is False
    assert len(window.drag_calls) == before


class _FakeView:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.background: str | None = None

    def set_background_color(self, rgba) -> None:
        self.background = rgba

    def get_settings(self):
        return SimpleNamespace()


class _FakeWebKit2:
    def __init__(self) -> None:
        self.init_kwargs: list[dict] = []
        self.fallback_calls: list[object] = []
        outer = self

        class WebView(_FakeView):
            def __init__(self, **kwargs) -> None:
                if outer.fail_init:
                    raise TypeError("unsupported keyword")
                super().__init__(**kwargs)
                outer.init_kwargs.append(kwargs)

            @staticmethod
            def new_with_user_content_manager(manager):
                outer.fallback_calls.append(manager)
                return _FakeView()

        self.WebView = WebView
        self.fail_init = False


def test_webview_with_content_manager_shares_the_main_context() -> None:
    webkit = _FakeWebKit2()
    app = window_helper.HelperApp(None, None, None, webkit, "MAIN-CONTEXT", Path("/tmp"))
    view = app._webview("OVERLAY-MANAGER")
    assert isinstance(view, _FakeView)
    assert webkit.init_kwargs == [
        {"user_content_manager": "OVERLAY-MANAGER", "web_context": "MAIN-CONTEXT"}
    ]
    assert webkit.fallback_calls == []


def test_webview_falls_back_when_combined_constructor_is_unavailable() -> None:
    webkit = _FakeWebKit2()
    webkit.fail_init = True
    app = window_helper.HelperApp(None, None, None, webkit, "MAIN-CONTEXT", Path("/tmp"))
    view = app._webview("OVERLAY-MANAGER")
    assert isinstance(view, _FakeView)
    assert webkit.fallback_calls == ["OVERLAY-MANAGER"]
