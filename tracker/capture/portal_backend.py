"""Best-effort GNOME/KDE Wayland capture (PipeWire via xdg-desktop-portal).

Not implemented for the MVP: portal ScreenCast requires an async D-Bus
handshake, a one-time user approval dialog, and PipeWire frame consumption.
The class exists so backend selection can fail with an actionable message
instead of silently choosing a black-screen backend.
"""

from __future__ import annotations

from ..geometry import Region, Size
from .base import CaptureBackend, CaptureError, CaptureFrame


class PortalBackend(CaptureBackend):
    name = "portal"
    supports_region = True

    @classmethod
    def is_available(cls) -> bool:
        return False

    def start(self) -> None:
        raise CaptureError(
            "PipeWire/xdg-desktop-portal capture is not implemented yet. "
            "On wlroots (Hyprland/Sway) install grim; on GNOME/KDE run the game "
            "in an X11 session or wait for portal support."
        )

    def grab(self, region: Region | None = None) -> CaptureFrame:  # pragma: no cover
        raise CaptureError("portal capture backend is unavailable")

    def screen_size(self) -> Size:  # pragma: no cover
        raise CaptureError("portal capture backend is unavailable")
