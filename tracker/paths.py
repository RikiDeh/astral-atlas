"""Locate application data in a source checkout or a frozen bundle.

A source checkout keeps the built UI in ``web/dist`` and the runtime assets
under ``assets/`` next to the repository root. A PyInstaller onedir bundle
stores those same files under ``sys._MEIPASS`` (``_internal``). Every runtime
module asks this helper instead of guessing from ``__file__``.
"""

from __future__ import annotations

import sys
from pathlib import Path

#: Subdirectory of the XDG data home used for the webview profile.
USER_DATA_DIR_NAME = "astral-atlas"


def is_frozen() -> bool:
    """Whether the process runs from a PyInstaller (or similar) bundle."""
    return bool(getattr(sys, "frozen", False))


def source_root() -> Path:
    """Repository root that contains ``tracker/`` (always the source tree)."""
    return Path(__file__).resolve().parents[1]


def bundle_root() -> Path:
    """Directory holding bundled data (``web/dist``, ``assets/...``)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return source_root()


def data_path(*parts: str) -> Path:
    """Resolve a bundled data path against the active bundle/source root."""
    return bundle_root().joinpath(*parts)


__all__ = [
    "USER_DATA_DIR_NAME",
    "bundle_root",
    "data_path",
    "is_frozen",
    "source_root",
]
