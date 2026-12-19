"""Single frozen entry point for Astral Atlas.

PyInstaller bundles this file as the executable. With no special argument it
starts the desktop shell (``scripts/run_desktop.py``); with ``--run-tracker``
it runs the coordinate tracker (``scripts/run_coord_tracker.py``) in the same
binary, so the desktop app can spawn the tracker without a system Python or a
loose ``.py`` file. ``TrackerControl`` uses that flag when frozen.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--run-tracker"]:
        from scripts.run_coord_tracker import main as tracker_main

        return tracker_main(args[1:])
    from scripts.run_desktop import main as desktop_main

    return desktop_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
