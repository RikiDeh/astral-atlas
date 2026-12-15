"""Capture backend registry and platform auto-detection.

Set ``WUWA_CAPTURE_BACKEND`` to force a backend at runtime, or pass an
explicit name through config/CLI. ``auto`` picks the safest available option
for the current OS/session (PRD FR-1).
"""

from __future__ import annotations

import os
import sys

from .base import CaptureBackend, CaptureError, CaptureFrame
from .bettercam_backend import BetterCamBackend
from .grim_backend import GrimBackend
from .mss_backend import MssBackend
from .portal_backend import PortalBackend

BACKENDS: dict[str, type[CaptureBackend]] = {
    GrimBackend.name: GrimBackend,
    MssBackend.name: MssBackend,
    BetterCamBackend.name: BetterCamBackend,
    PortalBackend.name: PortalBackend,
}
BACKEND_NAMES = tuple(BACKENDS)
OVERRIDE_ENV = "WUWA_CAPTURE_BACKEND"


def _is_wayland() -> bool:
    return (
        os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
        or bool(os.environ.get("WAYLAND_DISPLAY"))
    )


def available_backends() -> dict[str, bool]:
    """Map every known backend to its availability on this machine."""
    return {name: backend.is_available() for name, backend in BACKENDS.items()}


def detect_backend_name() -> str:
    """Choose a backend name for the current platform without instantiating it."""
    override = os.environ.get(OVERRIDE_ENV, "").strip().lower()
    if override and override != "auto":
        return override

    if sys.platform.startswith("win"):
        return "bettercam" if BetterCamBackend.is_available() else "mss"
    if sys.platform.startswith("linux"):
        if _is_wayland():
            # grim is the only fully tested Wayland path for wlroots sessions.
            return "grim" if GrimBackend.is_available() else "portal"
        return "mss"
    return "mss"


def create_backend(name: str = "auto", **options: object) -> CaptureBackend:
    """Instantiate a backend, validating availability with clear errors."""
    requested = (name or "auto").strip().lower()
    resolved = detect_backend_name() if requested == "auto" else requested
    backend_cls = BACKENDS.get(resolved)
    if backend_cls is None:
        raise CaptureError(
            f"unknown capture backend {resolved!r}; choose from {', '.join(BACKEND_NAMES)}"
        )
    if not backend_cls.is_available():
        hints = {
            "grim": "requires Wayland and the 'grim' package",
            "mss": "install with: pip install mss",
            "bettercam": "requires Windows and 'pip install bettercam'",
            "portal": "requires a system Python with dbus/GStreamer, "
            "xdg-desktop-portal, and PipeWire",
        }
        raise CaptureError(
            f"capture backend {resolved!r} is not available on this machine "
            f"({hints.get(resolved, 'platform unsupported')})"
        )
    try:
        return backend_cls(**options)  # type: ignore[arg-type]
    except TypeError as exc:
        raise CaptureError(f"invalid options for backend {resolved!r}: {exc}") from exc


__all__ = [
    "BACKENDS",
    "BACKEND_NAMES",
    "OVERRIDE_ENV",
    "CaptureBackend",
    "CaptureError",
    "CaptureFrame",
    "available_backends",
    "create_backend",
    "detect_backend_name",
]
