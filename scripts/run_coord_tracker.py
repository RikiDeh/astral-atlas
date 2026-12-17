#!/usr/bin/env python3
"""Live tracker driven by OCR of the in-game coordinate readout.

Reads the ``X,Y,Z`` number at the bottom-left and streams
``{x, y, world, confidence, state, timestamp, region, matches, scene}`` over the
WebSocket. ``world`` is the raw HUD readout (what the player sees), while
``x``/``y`` are the resolved pixel position on the clean region tiles. ``scene``
is the layered scene identified from the HUD minimap when several regions claim
the same coordinate (see :mod:`tracker.scene`).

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
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.config import AppConfig  # noqa: E402
from tracker.coordinates import (  # noqa: E402
    RegionFix,
    WorldCoordinate,
    game_to_pixel,
    load_all_regions,
    resolve_matches,
)
from tracker.ctc import CtcReader, resolve_model_path  # noqa: E402
from tracker.gate import LOCKED, PAUSED, SEARCHING, FixGate  # noqa: E402
from tracker.geometry import Region  # noqa: E402
from tracker.ocr import CoordinateReader  # noqa: E402
from tracker.scene import (  # noqa: E402
    LayeredSceneDetector,
    SceneDecision,
    SceneLock,
    SceneScore,
    minimap_box,
    minimap_crop,
)
from tracker.server import ServerError, TrackerServer  # noqa: E402

# Band geometry in a 1920x1080 frame. The coordinate readout lives in the
# bottom-left corner; the date/time follows it. Both are scaled with the window.
BAND_Y = (1030, 1080)
BAND_X1 = 440
TIGHT_FRACTION = 0.11  # ends just after X,Y (keeps the leading minus)
WIDE_FRACTION = 0.19  # includes the date (magnitudes only)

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


def capture_is_stale(now_mono: float, last_fresh_at: float) -> bool:
    """Whether the portal source stopped delivering new frames."""
    return now_mono - last_fresh_at > CAPTURE_STALE_SECONDS


def grab_full_screen():
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        path = Path(handle.name)
    try:
        subprocess.run(["grim", str(path)], check=True, capture_output=True)
        return cv2.imread(str(path))
    except (subprocess.CalledProcessError, OSError):
        return None
    finally:
        path.unlink(missing_ok=True)


def band_from_full(image):
    height, width = image.shape[:2]
    y0 = int(BAND_Y[0] * height / REFERENCE_SIZE[1])
    y1 = int(BAND_Y[1] * height / REFERENCE_SIZE[1])
    x1 = max(1, int(BAND_X1 * width / REFERENCE_SIZE[0]))
    return image[y0:y1, 0:x1]


def band_top(frame_height: int) -> int:
    return int(BAND_Y[0] * frame_height / REFERENCE_SIZE[1])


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
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument(
        "--maps",
        type=Path,
        default=ROOT / "assets" / "appsample_cache" / "maps",
        help="Chart manifests used to resolve HUD coordinates",
    )
    parser.add_argument(
        "--scene-maps",
        type=Path,
        default=ROOT / "assets" / "maps",
        help="Legacy Kuro region maps used by the minimap scene detector",
    )
    parser.add_argument("--backend", choices=("portal", "grim"), default="portal")
    parser.add_argument("--fps", type=float, default=2.0)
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
            "Pin a scene/frame (e.g. 906 Lahai) when sub-map coordinates "
            "overlap the overworld; default is auto (overworld first)"
        ),
    )
    parser.add_argument(
        "--tiles",
        type=Path,
        default=ROOT / "assets" / "kuro_cache" / "tiles",
        help="Kuro tile cache used to identify the layered scene from the minimap",
    )
    parser.add_argument(
        "--scene",
        action="store_true",
        help=(
            "Enable the experimental minimap palette scene detector. Off by "
            "default: layered maps that share coordinates keep the user's "
            "chosen chart instead of guessing from colours."
        ),
    )
    parser.add_argument(
        "--no-scene",
        action="store_true",
        help="Disable minimap scene detection (default; kept for scripts)",
    )
    return parser


async def run(args: argparse.Namespace) -> int:
    config = AppConfig.load_or_default(args.config)
    regions = load_all_regions(args.maps)
    if not regions:
        raise SystemExit(f"no region manifests in {args.maps}")

    portal = None
    band_region = None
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
        if args.backend == "portal":
            from tracker.capture.portal_backend import PortalBackend

            portal = PortalBackend()
            portal.start()
            win = portal.screen_size()
            size = (win.width, win.height)
            sy = win.height / REFERENCE_SIZE[1]
            sx = win.width / REFERENCE_SIZE[0]
            band_region = Region(
                x=0,
                y=int(BAND_Y[0] * sy),
                width=max(1, int(BAND_X1 * sx)),
                height=max(1, int(round((BAND_Y[1] - BAND_Y[0]) * sy))),
            )
            band_origin = (0, band_region.y)
        else:
            probe = grab_full_screen()
            if probe is None:
                raise SystemExit("grim capture failed")
            size = (probe.shape[1], probe.shape[0])
            band_origin = (0, band_top(size[1]))

    reader, reader_label = build_reader(args, size)
    reader_box = getattr(reader, "_box", None)

    regions_by_name = {meta.region: meta for meta in regions}
    # The minimap scene detector samples the local Kuro tile cache, which is
    # indexed by the legacy region names; appsample chart manifests point back
    # to that region with ``scene_region``.
    legacy_by_name: dict[str, object] = {}
    if args.scene_maps.is_dir():
        legacy_by_name = {
            meta.region: meta for meta in load_all_regions(args.scene_maps)
        }
    scene_detector: LayeredSceneDetector | None = None
    single_frame = args.once or args.image is not None
    scene_lock = SceneLock(confirm=1, release=1) if single_frame else SceneLock()
    if args.no_scene or not args.scene:
        scene_label = "off"
    elif args.frame is not None:
        scene_label = "off (frame pinned)"
    else:
        detector = LayeredSceneDetector(args.tiles)
        if detector.available:
            scene_detector = detector
            scene_label = f"minimap ({args.tiles})"
        else:
            scene_label = f"off (no tiles at {args.tiles})"

    host = args.host if args.host is not None else config.server.host
    port = args.port if args.port is not None else config.server.port
    server = None if args.no_server else TrackerServer(host, port)
    period = 1.0 / args.fps if args.fps > 0 else 0.5
    deadline = time.monotonic() + args.duration if args.duration else None

    if portal is not None:
        print(f"backend  : portal band {band_region.to_dict()}", flush=True)
    if server is not None:
        await server.start()
        print(f"websocket: ws://{host}:{server.port}", flush=True)
    print(
        f"maps     : {len(regions)} regions | fps={args.fps} | reader={reader_label}",
        flush=True,
    )
    print(f"scene    : {scene_label}", flush=True)

    minimap_region = None
    if portal is not None:
        box = minimap_box(size)
        if box is not None:
            minimap_region = Region(x=box[0], y=box[1], width=box[2], height=box[2])
        else:
            scene_detector = None

    async def detect_scene(
        matches: list[RegionFix],
        full_frame,
        coord: WorldCoordinate | None,
    ) -> SceneDecision | None:
        """Grab the HUD minimap and let the detector rank the candidates."""

        def work():
            if coord is None:
                return None
            minimap = None
            if full_frame is not None:
                minimap = minimap_crop(full_frame)
            elif portal is not None and minimap_region is not None:
                minimap = portal.grab(minimap_region).image
            if minimap is None or minimap.size == 0:
                return None
            candidates = []
            slugs_by_legacy: dict[str, list[str]] = {}
            seen_legacy: set[str] = set()
            for fix in matches:
                meta = regions_by_name.get(fix.region)
                if meta is None:
                    continue
                legacy_name = meta.scene_region or meta.region
                legacy = legacy_by_name.get(legacy_name)
                if legacy is None:
                    continue
                slugs_by_legacy.setdefault(legacy_name, []).append(fix.region)
                if legacy_name in seen_legacy:
                    continue
                seen_legacy.add(legacy_name)
                lx, ly = game_to_pixel(
                    coord.x, coord.y, legacy.min_x, legacy.max_y
                )
                if 0.0 <= lx <= legacy.width and 0.0 <= ly <= legacy.height:
                    candidates.append((legacy, lx, ly))
            if not candidates:
                return None
            decision = scene_lock.update(
                scene_detector.score(minimap, candidates)
            )
            legacy_winner = decision.region
            if not decision.stable or legacy_winner is None:
                return decision
            slugs = slugs_by_legacy.get(legacy_winner, [])
            if len(slugs) != 1:
                # Several charts share this legacy patch and we cannot tell
                # them apart from the minimap; stay on the user's choice.
                return SceneDecision(
                    region=None,
                    margin=decision.margin,
                    scores=decision.scores,
                )
            slug = slugs[0]
            scores = tuple(
                SceneScore(
                    region=(
                        slugs_by_legacy[score.region][0]
                        if len(slugs_by_legacy.get(score.region, [])) == 1
                        else score.region
                    ),
                    distance=score.distance,
                )
                for score in decision.scores
            )
            return SceneDecision(
                region=slug,
                margin=decision.margin,
                scores=scores,
            )

        try:
            return await asyncio.to_thread(work)
        except Exception as exc:  # noqa: BLE001 - never stop tracking for this
            print(f"  scene error: {exc}", flush=True)
            return None

    gate = FixGate(confirm_frames=1 if (args.once or args.image is not None) else 2)
    last_fix: RegionFix | None = None
    last_matches: list[RegionFix] = []
    last_scene: dict[str, object] | None = None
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

            def read_frame():
                nonlocal last_sequence, last_fresh_at
                full = None
                if image is not None:
                    grabbed = band
                    full = image
                elif portal is not None:
                    captured = portal.grab(band_region)
                    grabbed = captured.image
                    sequence = captured.sequence
                    if sequence is not None:
                        now_mono = time.monotonic()
                        if sequence != last_sequence:
                            last_sequence = sequence
                            last_fresh_at = now_mono
                        if capture_is_stale(now_mono, last_fresh_at):
                            # The captured window stopped delivering frames
                            # (closed, minimised or frozen pipeline); its last
                            # image must not keep the tracker locked.
                            return None, grabbed, full, True
                else:
                    full = grab_full_screen()
                    if full is None:
                        return None, None, None, False
                    grabbed = band_from_full(full)
                if grabbed is None:
                    return None, None, None, False
                return reader.read(grabbed, band_origin), grabbed, full, False

            try:
                # OCR is blocking; run it off the event loop so the WebSocket
                # server keeps accepting clients during the first (slow) model
                # load and each frame.
                result, frame, full, stale_capture = await asyncio.to_thread(read_frame)
            except Exception as exc:  # noqa: BLE001 - keep tracking through hiccups
                result, frame, full, stale_capture = None, None, None, False
                print(f"  capture error: {exc}", flush=True)

            # The HUD fades out and back in (menus, combat, transitions), and a
            # half-faded readout is where the model flips digits. Compare the
            # readout crop with the previous frame: while it is changing, hold
            # the last good read instead of trusting a transition frame.
            if frame is not None and not stale_capture:
                y0 = reader_box[0] - band_origin[1] if reader_box else 0
                strip = reader_box[1] if reader_box else 0
                width = reader_box[2] if reader_box else 0
                crop = frame[max(0, y0) : max(0, y0) + strip, 0:width]
                changed = (
                    last_crop is not None
                    and last_crop.shape == crop.shape
                    and float(
                        np.abs(crop.astype(np.int16) - last_crop.astype(np.int16)).mean()
                    )
                    > TRANSITION_DIFF
                )
                now_mono = time.monotonic()
                holding = hold_transition_read(
                    changed, last_band_read, now_mono - last_good_read_at
                )
                if holding:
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

            state = gate.offer(coord, timestamp)
            fix = None
            matches: list[RegionFix] = []
            scene: dict[str, object] | None = None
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
                    if scene_detector is not None and len(matches) > 1:
                        decision = await detect_scene(matches, full, gate.coord)
                        if decision is not None and decision.stable:
                            last_scene = {
                                "region": decision.region,
                                "margin": round(decision.margin, 3),
                                "scores": {
                                    score.region: round(score.distance, 3)
                                    for score in decision.scores
                                },
                            }
                        else:
                            last_scene = None
                    else:
                        scene_lock.reset()
                        last_scene = None
                    scene = last_scene
            elif state == PAUSED:
                fix = last_fix
                matches = last_matches
                scene = last_scene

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
                    "scene": scene,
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
                    "scene": scene,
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
                    "scene": None,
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
                f"conf={payload['confidence']}"
                f"{' scene=' + str(scene['region']) if scene else ''}{detail}",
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
        if portal is not None:
            portal.stop()
        if server is not None:
            await server.stop()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run(args))
    except ServerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
