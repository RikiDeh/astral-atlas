"""Locate application data in a source checkout or a frozen bundle.

A source checkout keeps the built UI in ``web/dist`` and the runtime assets
under ``assets/`` next to the repository root. A PyInstaller onedir bundle
stores those same files under ``sys._MEIPASS`` (``_internal``). Every runtime
module asks this helper instead of guessing from ``__file__``.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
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


def system_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for spawning system binaries/interpreters from the bundle.

    PyInstaller prepends the bundle's ``_internal`` directory to
    ``LD_LIBRARY_PATH`` and saves the previous value in
    ``LD_LIBRARY_PATH_ORIG``. That path must never reach a system program:
    ``hyprctl``, ``grim``, ``xdg-open`` and the system ``python3`` then load the
    bundle's older libstdc++/glib/readline and die with undefined symbols or
    missing GLIBCXX versions. Restore the pre-bundle search path; only frozen
    Linux processes are affected, so source runs pass through unchanged.
    """
    source = os.environ if environ is None else environ
    env = dict(source)
    if not (is_frozen() and sys.platform.startswith("linux")):
        return env
    original = source.get("LD_LIBRARY_PATH_ORIG")
    if original is not None:
        if original:
            env["LD_LIBRARY_PATH"] = original
        else:
            env.pop("LD_LIBRARY_PATH", None)
        return env
    current = env.get("LD_LIBRARY_PATH", "")
    if not current:
        return env
    roots = {str(bundle_root().resolve())}
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.add(str(Path(meipass).resolve()))
    kept: list[str] = []
    for entry in current.split(os.pathsep):
        if not entry:
            continue
        try:
            resolved = str(Path(entry).resolve())
        except OSError:
            resolved = entry
        if any(resolved == root or resolved.startswith(root + os.sep) for root in roots):
            continue
        kept.append(entry)
    if kept:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(kept)
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


__all__ = [
    "USER_DATA_DIR_NAME",
    "bundle_root",
    "data_path",
    "is_frozen",
    "source_root",
    "system_env",
    "system_python_env",
]


#: Backwards-compatible alias for callers that only spawn system Python.
system_python_env = system_env
