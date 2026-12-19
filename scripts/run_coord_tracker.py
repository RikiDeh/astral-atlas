#!/usr/bin/env python3
"""Live tracker driven by OCR of the in-game coordinate readout.

Reads the ``X,Y,Z`` number at the bottom-left and streams
``{x, y, world, confidence, state, timestamp, region, matches}`` over the
WebSocket. ``world`` is the raw HUD readout (what the player sees), while
``x``/``y`` are the resolved pixel position on the clean region tiles.
Coordinates that match several layered maps are all published in ``matches``;
the UI keeps the player's chosen chart unless exactly one region matches.

Capture backends:

* ``portal`` (default): grabs only the bottom-left band from the WuWa *window*
  surface. Works even when the game is behind another window / on another
  workspace — always-on, like the minimap tracker.
* ``grim``: full-screen capture (only while the game is the visible window).

The readout is a tiny, low-contrast font: the leading minus of ``X`` is often
dropped when the date is in the same crop, while the internal minuses survive.
The reader therefore takes the ``X`` sign from a tight crop and the magnitudes
from a wider crop (see :mod:`tracker.ocr`), and a debounce gate requires two
agreeing frames before locking (see :mod:`tracker.gate`).

Example:
    python scripts/run_coord_tracker.py --backend portal --duration 300
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker import __version__  # noqa: E402
from tracker.config import AppConfig  # noqa: E402
from tracker.coordinates import (  # noqa: E402
    RegionFix,
    WorldCoordinate,
    load_all_regions,
    resolve_matches,
)
from tracker.ctc import (  # noqa: E402
    CtcReader,
    resolve_model_path,
)
from tracker.gate import LOCKED, PAUSED, SEARCHING, FixGate  # noqa: E402
from tracker.geometry import Region, pillarbox_offsets  # noqa: E402
from tracker.ocr import (  # noqa: E402
    TIGHT_FRACTION,
    WIDE_FRACTION,
    CoordinateReader,
)
from tracker.paths import bundle_root  # noqa: E402
from tracker.server import ServerError, TrackerServer  # noqa: E402
from tracker.visibility import game_visible, resolve_game_classes  # noqa: E402

# Band geometry in a 1920x1080 frame. The coordinate readout lives in the
# bottom-left corner; the date/time follows it. Both are scaled with the window.
BAND_Y = (1030, 1080)
BAND_X1 = 440

REFERENCE_SIZE = (1920, 1080)

DUMP_LIMIT = 20

# Mean absolute pixel change of the readout crop above which a frame is a HUD
# transition (fade, flash) and its OCR result is not trusted.
TRANSITION_DIFF = 6.0

# Hold the last good read through a HUD fade for at most this long. Without a
# cap a permanently changing capture (another window, video) would keep the
# tracker LOCKED on an old coordinate forever.
HUD_HOLD_SECONDS = 2.0

# Portal frames stop advancing when the captured window closes or freezes;
# after this long without a new source frame the capture is treated as lost.
CAPTURE_STALE_SECONDS = 5.0


def hold_transition_read(changed: bool, last_read, elapsed: float) -> bool:
    """Whether a changed HUD crop should reuse the last good read.

    Only a short fade may be bridged; a capture that keeps changing without
    ever yielding a fresh read (another window, a video) must fall through to
    normal OCR so the gate can release the stale lock.
    """
    return (
        changed
        and last_read is not None
        and last_read.coord is not None
        and elapsed <= HUD_HOLD_SECONDS
    )


def crop_unchanged(previous: np.ndarray | None, current: np.ndarray) -> bool:
    """Whether the readout crop is byte-identical to the previous frame.

    Standing still or sitting in a menu makes the game redraw the same pixels;
    identical pixels cannot hold a different coordinate, so the OCR pass can be
    skipped entirely (FR-4) and the last read reused.
    """
    if previous is None or previous.shape != current.shape:
        return False
    return bool(np.array_equal(previous, current))


def capture_is_stale(now_mono: float, last_fresh_at: float) -> bool:
    """Whether the portal source stopped delivering new frames."""
    return now_mono - last_fresh_at > CAPTURE_STALE_SECONDS


def band_width_for(width: int, height: int) -> int:
    """Width of the HUD band, widened when an ultrawide screen pillarboxes the game.

    A 21:9/32:9 monitor either stretches the HUD to the screen edge (x=0) or
    centers a 16:9 image, pushing the readout right by the pillarbox bar. The
    band starts at x=0 and must cover both, or the readout would sit outside it.
    """
    base = max(1, int(BAND_X1 * width / REFERENCE_SIZE[0]))
    shift = max(pillarbox_offsets(width, height), default=0)
    return min(width, base + shift)


def band_from_full(image):
    height, width = image.shape[:2]
    y0 = int(BAND_Y[0] * height / REFERENCE_SIZE[1])
    y1 = int(BAND_Y[1] * height / REFERENCE_SIZE[1])
    x1 = band_width_for(width, height)
    return image[y0:y1, 0:x1]


def band_top(frame_height: int) -> int:
    return int(BAND_Y[0] * frame_height / REFERENCE_SIZE[1])


def band_region_for(size: tuple[int, int]) -> Region:
    """The bottom-left coordinate band for a captured surface of ``size``."""
    width, height = size
    sy = height / REFERENCE_SIZE[1]
    return Region(
        x=0,
        y=int(BAND_Y[0] * sy),
        width=band_width_for(width, height),
        height=max(1, int(round((BAND_Y[1] - BAND_Y[0]) * sy))),
    )


def resolve_backend_name(name: str) -> str:
    """Pick the capture backend name.

    ``auto`` uses the platform default (``grim`` on wlroots Wayland, ``mss``
    on X11/Windows, ``bettercam`` on Windows): it only grabs on demand, which
    keeps the compositor idle. ``portal`` grabs the game *window* and keeps
    tracking while the player switches workspaces, but on Hyprland an open
    screencast session makes the compositor copy the full window on the CPU
    (~65-83% of a core measured at 2560x1440), so it is opt-in only.
    """
    if name != "auto":
        return name
    from tracker.capture import detect_backend_name

    return detect_backend_name()


def create_capture_backend(name: str, output: str | None = None):
    """Instantiate the capture backend for the coordinate tracker.

    ``output`` selects a monitor for ``grim`` (useful on compositors without
    ``hyprctl`` where the visibility gate cannot discover the game's monitor).
    """
    if name == "portal":
        from tracker.capture.portal_backend import PortalBackend

        return PortalBackend(output=output)
    from tracker.capture import create_backend

    if name == "grim":
        return create_backend(name, output=output)
    if name == "mss":
        # mss can target a monitor by name too, so the multi-monitor follow
        # works on X11 as well as with grim.
        return create_backend(name, output=output)
    return create_backend(name)


def build_reader(args: argparse.Namespace, size: tuple[int, int]):
    """Prefer the 1 MB CTC model; fall back to general OCR only if needed."""
    if args.reader in ("auto", "ctc"):
        path = resolve_model_path(args.ctc_model)
        if path.is_file():
            try:
                reader = CtcReader(path, size)
                reader.warmup()
                return reader, f"ctc ({path.name})"
            except Exception as exc:  # noqa: BLE001 - report and fall back
                if args.reader == "ctc":
                    raise SystemExit(f"CTC reader failed: {exc}") from exc
                print(f"reader   : ctc unavailable ({exc}); using RapidOCR", flush=True)
        elif args.reader == "ctc":
            raise SystemExit(
                f"CTC model not found: {path}\n"
                "Run: python scripts/fetch_ctc_model.py"
            )

    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        raise SystemExit(
            "No OCR reader available. Run scripts/fetch_ctc_model.py for the "
            "fast 1 MB CTC model, or pip install rapidocr-onnxruntime."
        ) from None

    tight_px = max(1, int(TIGHT_FRACTION * size[0]))
    wide_px = max(tight_px + 1, int(WIDE_FRACTION * size[0]))
    reader = CoordinateReader(RapidOCR(), tight_px, wide_px)
    reader.warmup()
    return reader, f"rapidocr (tight {tight_px}px, wide {wide_px}px)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--version", action="version", version=f"Astral Atlas tracker {__version__}"
    )
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument(
        "--maps",
        type=Path,
        default=bundle_root() / "assets" / "appsample_cache" / "maps",
        help="Chart manifests used to resolve HUD coordinates",
    )
    parser.add_argument(
        "--backend",
        default="auto",
        help=(
            "Capture backend: auto (portal window capture when available, "
            "else the platform default), portal, grim, mss, bettercam"
        ),
    )
    parser.add_argument("--fps", type=float, default=2.0)
    parser.add_argument(
        "--output",
        default=None,
        help=(
            "Monitor name for grim (e.g. HDMI-A-1). Default: grim picks the "
            "focused monitor and follows the game's monitor when hyprctl reports it"
        ),
    )
    parser.add_argument(
        "--game-class",
        default=None,
        metavar="TOKENS",
        help=(
            "Comma-separated window class tokens identifying the game "
            "(default: steam_app_, wuthering, client-win64; env WUWA_GAME_CLASSES)"
        ),
    )
    parser.add_argument("--duration", type=float, default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--no-server", action="store_true")
    parser.add_argument("--once", action="store_true", help="Single frame, then exit")
    parser.add_argument("--image", type=Path, default=None, help="Test a saved full frame")
    parser.add_argument("--dump-dir", type=Path, default=None, help="Save bands on failed reads")
    parser.add_argument("--debug", action="store_true", help="Print the OCR text")
    parser.add_argument(
        "--reader",
        choices=("auto", "ctc", "rapid"),
        default="auto",
        help="Coordinate reader (auto: CTC model if present, else RapidOCR)",
    )
    parser.add_argument(
        "--ctc-model",
        type=Path,
        default=None,
        help="Path to coord_ctc_v1.onnx (default: assets/models/ or WUWA_CTC_MODEL)",
    )
    parser.add_argument(
        "--frame",
        type=int,
        default=None,
        help=(
            "Pin a frame (e.g. 906 Lahai) when sub-map coordinates overlap "
            "the overworld; default is overworld first"
        ),
    )
    return parser


async def run(args: argparse.Namespace) -> int:
    config = AppConfig.load_or_default(args.config)
    regions = load_all_regions(args.maps)
    if not regions:
        raise SystemExit(f"no region manifests in {args.maps}")
    game_classes = resolve_game_classes(args.game_class)

    backend = None
    backend_name = ""
    band_region: Region | None = None
    band_origin = (0, 0)
    size = None
    if args.image is not None:
        image = cv2.imread(str(args.image))
        if image is None:
            raise SystemExit(f"cannot read {args.image}")
        size = (image.shape[1], image.shape[0])
        band = band_from_full(image)
        band_origin = (0, band_top(size[1]))
    else:
        image = None
        band = None
        backend_name = resolve_backend_name(args.backend)
        try:
            backend = create_capture_backend(backend_name, args.output)
            backend.start()
            win = backend.screen_size()
        except Exception as exc:  # noqa: BLE001 - report the backend failure clearly
            raise SystemExit(f"capture backend {backend_name!r} failed: {exc}") from exc
        size = (win.width, win.height)
        band_region = band_region_for(size)
        band_origin = (0, band_region.y)
        # A backend that crops upstream (portal) reports its own band geometry;
        # the OCR origin must match what the frames actually contain.
        reported_band = getattr(backend, "band", None)
        if reported_band is not None:
            band_region = Region(
                x=reported_band[0],
                y=reported_band[1],
                width=reported_band[2],
                height=reported_band[3],
            )
            band_origin = (band_region.x, band_region.y)

    reader, reader_label = build_reader(args, size)
    reader_box = getattr(reader, "_box", None)

    host = args.host if args.host is not None else config.server.host
    port = args.port if args.port is not None else config.server.port
    server = None if args.no_server else TrackerServer(host, port)
    period = 1.0 / args.fps if args.fps > 0 else 0.5
    deadline = time.monotonic() + args.duration if args.duration else None

    if backend is not None:
        print(
            f"backend  : {backend_name} band {band_region.to_dict() if band_region else None}",
            flush=True,
        )
    if server is not None:
        await server.start()
        print(f"websocket: ws://{host}:{server.port}", flush=True)
    print(
        f"maps     : {len(regions)} regions | fps={args.fps} | reader={reader_label}",
        flush=True,
    )
    if backend is not None and backend_name != "portal":
        print(f"gate     : classes {', '.join(game_classes)}", flush=True)

    gate = FixGate(confirm_frames=1 if (args.once or args.image is not None) else 2)
    last_fix: RegionFix | None = None
    last_matches: list[RegionFix] = []
    last_coord: WorldCoordinate | None = None
    failures = 0
    dumps = 0
    if args.dump_dir is not None:
        args.dump_dir.mkdir(parents=True, exist_ok=True)

    try:
        last_crop: np.ndarray | None = None
        last_band_read = None
        last_good_read_at = 0.0
        last_sequence: int | None = None
        last_fresh_at = time.monotonic()
        while True:
            started = time.monotonic()
            timestamp = time.time()

            def grab_band():
                """Capture one band; OCR happens after the frame-diff check.

                Returns ``(frame, stale, hidden)``: ``stale`` means the portal
                source stopped delivering frames, ``hidden`` means the game
                window is not on screen so there is nothing to read.
                """
                nonlocal last_sequence, last_fresh_at, band_region, band_origin
                nonlocal size, reader, reader_box
                if image is not None:
                    return band, False, False
                # Screen capture only sees what is on screen. While the game is
                # behind another workspace the compositor is not drawing it, so
                # grabbing would read the wrong window. Skip the grab and keep
                # the last position until the game is visible again. The portal
                # backend captures the window itself and is exempt.
                if backend_name != "portal":
                    visibility = game_visible(classes=game_classes)
                    if visibility.visible is False:
                        return None, False, True
                    # Multi-monitor: grim captures the focused monitor, so point
                    # it at the one showing the game (and follow its resolution).
                    if (
                        visibility.monitor
                        and hasattr(backend, "select_output")
                        and backend.select_output(visibility.monitor)
                    ):
                        new_size = backend.screen_size()
                        size = (new_size.width, new_size.height)
                        band_region = band_region_for(size)
                        band_origin = (0, band_region.y)
                        reader.set_frame_size(size)
                        reader_box = getattr(reader, "_box", None)
                captured = backend.grab(band_region)
                sequence = getattr(captured, "sequence", None)
                if sequence is not None:
                    now_mono = time.monotonic()
                    if sequence != last_sequence:
                        last_sequence = sequence
                        last_fresh_at = now_mono
                    if capture_is_stale(now_mono, last_fresh_at):
                        # The captured window stopped delivering frames
                        # (closed, minimised or frozen pipeline); its last
                        # image must not keep the tracker locked.
                        return captured.image, True, False
                return captured.image, False, False

            try:
                # Capture and OCR are blocking; run them off the event loop so
                # the WebSocket server keeps accepting clients during the first
                # (slow) model load and each frame.
                frame, stale_capture, hidden = await asyncio.to_thread(grab_band)
            except Exception as exc:  # noqa: BLE001 - keep tracking through hiccups
                frame, stale_capture, hidden = None, False, False
                print(f"  capture error: {exc}", flush=True)

            result = None
            if frame is not None and not stale_capture:
                y0 = reader_box[0] - band_origin[1] if reader_box else 0
                strip = reader_box[1] if reader_box else 0
                width = reader_box[2] if reader_box else 0
                # On a pillarboxed ultrawide the readout starts right of the
                # black bar; crop where the reader last found it so the
                # frame-diff skip compares the actual readout pixels.
                x0 = int(getattr(reader, "readout_x", 0) or 0)
                crop = frame[max(0, y0) : max(0, y0) + strip, x0 : x0 + width]

                # Frame-diff skip (FR-4): the game redraws the same pixels when
                # standing still or in a menu, and identical pixels cannot hold
                # a different coordinate, so the OCR pass is skipped entirely.
                if crop_unchanged(last_crop, crop) and last_band_read is not None:
                    result = last_band_read
                else:
                    try:
                        result = await asyncio.to_thread(
                            reader.read, frame, band_origin
                        )
                    except Exception as exc:  # noqa: BLE001 - keep tracking
                        result = None
                        print(f"  read error: {exc}", flush=True)

                    # The HUD fades out and back in (menus, combat, transitions),
                    # and a half-faded readout is where the model flips digits.
                    # While the crop is changing, hold the last good read instead
                    # of trusting a transition frame.
                    changed = (
                        last_crop is not None
                        and last_crop.shape == crop.shape
                        and float(
                            np.abs(crop.astype(np.int16) - last_crop.astype(np.int16)).mean()
                        )
                        > TRANSITION_DIFF
                    )
                    now_mono = time.monotonic()
                    if hold_transition_read(
                        changed, last_band_read, now_mono - last_good_read_at
                    ):
                        result = last_band_read
                    else:
                        last_crop = crop.copy()
                        if result is not None and result.coord is not None:
                            # Only a real, fresh read replaces the held one.
                            last_band_read = result
                            last_good_read_at = now_mono

            coord = result.coord if result is not None else None
            if coord is None:
                failures += 1
                if (
                    args.dump_dir is not None
                    and frame is not None
                    and dumps < DUMP_LIMIT
                    and failures % 10 == 0
                ):
                    path = args.dump_dir / f"band_fail_{dumps:03d}.png"
                    cv2.imwrite(str(path), frame)
                    dumps += 1
            else:
                failures = 0

            if hidden:
                # The game is on another workspace: keep the last fix on screen
                # instead of expiring it, and do not count it as a failed read.
                state = gate.hold(timestamp)
                coord = None
            else:
                state = gate.offer(coord, timestamp)
            fix = None
            matches: list[RegionFix] = []
            if state == LOCKED and gate.coord is not None:
                matches = resolve_matches(gate.coord, regions, frame=args.frame)
                if not matches:
                    # Confirmable read but outside every mapped region: don't
                    # publish a bogus dot; wait for a new consensus.
                    gate.reset()
                    state = SEARCHING
                else:
                    fix = matches[0]
                    last_fix = fix
                    last_matches = matches
                    last_coord = gate.coord
            elif state == PAUSED:
                fix = last_fix
                matches = last_matches

            def match_payload(items: list[RegionFix]) -> list[dict[str, object]]:
                return [
                    {"region": item.region, "x": round(item.x, 1), "y": round(item.y, 1)}
                    for item in items
                ]

            def world_payload(
                coord: WorldCoordinate | None,
            ) -> dict[str, float] | None:
                if coord is None:
                    return None
                return {
                    "x": round(coord.x, 1),
                    "y": round(coord.y, 1),
                    "z": round(coord.z, 1),
                }

            if state == LOCKED and fix is not None:
                payload = {
                    "x": round(fix.x, 1),
                    "y": round(fix.y, 1),
                    "world": world_payload(last_coord),
                    "confidence": round(min(1.0, result.confidence), 3)
                    if result is not None
                    else 0.0,
                    "state": LOCKED,
                    "timestamp": timestamp,
                    "region": fix.region,
                    "matches": match_payload(matches),
                }
            elif state == PAUSED and last_fix is not None:
                payload = {
                    "x": round(last_fix.x, 1),
                    "y": round(last_fix.y, 1),
                    "world": world_payload(last_coord),
                    "confidence": 0.0,
                    "state": PAUSED,
                    "timestamp": timestamp,
                    "region": last_fix.region,
                    "matches": match_payload(matches),
                }
            else:
                payload = {
                    "x": None,
                    "y": None,
                    "world": None,
                    "confidence": 0.0,
                    "state": SEARCHING,
                    "timestamp": timestamp,
                    "region": None,
                    "matches": [],
                }

            if server is not None:
                await server.publish(payload)

            stamp = time.strftime("%H:%M:%S", time.localtime(timestamp))
            detail = ""
            if args.debug and result is not None:
                detail = f" | text={result.tight_text!r}"
                if result.wide_text:
                    detail += f" wide={result.wide_text!r}"
            elif result is not None:
                detail = f" | {result.tight_text[:42]!r}"
            print(
                f"[{stamp}] {payload['state']:<9} region={payload['region']} "
                f"x={payload['x']} y={payload['y']} "
                f"conf={payload['confidence']}{detail}",
                flush=True,
            )
            if args.once or (args.image is not None and args.duration is None):
                break
            if deadline is not None and time.monotonic() >= deadline:
                break
            remaining = period - (time.monotonic() - started)
            await asyncio.sleep(max(0.0, remaining))
        return 0
    finally:
        if backend is not None:
            backend.stop()
        if server is not None:
            await server.stop()


def limit_opencv_threads(threads: int = 1) -> None:
    """Keep OpenCV single-threaded.

    The readout band is tiny (~440x50 px), but OpenCV's default thread pool is
    sized from the core count: on a 16-core box every small resize/colour
    conversion spun up 16 threads, burning ~4x the CPU for the same wall time.
    One thread keeps the tracker friendly to low-spec machines and laptops.
    """
    try:
        cv2.setNumThreads(max(1, threads))
    except Exception:  # pragma: no cover - defensive, cv2 always supports it
        return


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    limit_opencv_threads()
    try:
        return asyncio.run(run(args))
    except ServerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
