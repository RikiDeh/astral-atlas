#!/usr/bin/env python3
"""Run the live tracker: capture minimap -> CV matcher -> WebSocket (5 Hz).

Live capture:
    python scripts/run_tracker.py --map assets/sample_map_zoom_in.png

Replay a screenshot (useful for UI work):
    python scripts/run_tracker.py --source image --image assets/sample_screen.png \
        --map assets/sample_map_zoom_in.png

Open the web UI separately (`cd web && npm run dev`). Bind LAN only explicitly:
    python scripts/run_tracker.py --map ... --host 0.0.0.0
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker.bridge import BridgeError, load_bridge  # noqa: E402
from tracker.capture import CaptureError, create_backend, detect_backend_name  # noqa: E402
from tracker.config import AppConfig, CalibrationError, ConfigError  # noqa: E402
from tracker.coordinates import WorldCoordinate, load_all_regions, resolve_fix  # noqa: E402
from tracker.cv import MapMatcher, MatchingError, PositionTracker, TrackState  # noqa: E402
from tracker.geometry import GeometryError, Region, parse_region  # noqa: E402
from tracker.imageio import ImageIOError, read_image  # noqa: E402
from tracker.server import ServerError, TrackerServer  # noqa: E402


class ImageSource:
    def __init__(self, path: Path, roi: Region) -> None:
        self.image = read_image(path)
        if roi.right > self.image.shape[1] or roi.bottom > self.image.shape[0]:
            raise GeometryError(f"ROI {roi.to_dict()} is outside {path}")
        self.roi = roi
        self.description = f"image {path}"

    def grab(self) -> np.ndarray:
        return self.image[self.roi.y : self.roi.bottom, self.roi.x : self.roi.right].copy()

    def close(self) -> None:
        pass


class LiveSource:
    def __init__(
        self,
        config: AppConfig,
        roi_override: Region | None,
        output: str | None,
        backend_override: str | None = None,
    ) -> None:
        backend_name = backend_override or config.capture.backend
        options: dict[str, object] = {}
        if output:
            options["output"] = output
        self.backend = create_backend(backend_name, **options)
        self.backend.start()
        try:
            screen = self.backend.screen_size()
            if roi_override is not None:
                self.roi = self.backend.validate_region(roi_override)
            elif config.calibration is not None:
                self.roi = config.calibration.resolve_roi(screen)
            else:
                raise CalibrationError("no calibration; run scripts/calibrate_roi.py")
        except Exception:
            self.backend.stop()
            raise
        resolved = detect_backend_name() if backend_name == "auto" else backend_name
        self.description = f"{resolved} {screen.width}x{screen.height}"

    def grab(self) -> np.ndarray:
        return self.backend.grab(self.roi).image

    def close(self) -> None:
        self.backend.stop()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run live minimap tracking and broadcast over WebSocket.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument(
        "--map",
        type=Path,
        default=Path("assets/sample_map_zoom_in.png"),
        help="World-map image used for matching",
    )
    parser.add_argument("--scale", type=float, default=None, help="Override scale_ratio")
    parser.add_argument(
        "--region",
        default=None,
        help="Region id to tag on the WebSocket payload (e.g. ingame)",
    )
    parser.add_argument(
        "--bridge",
        type=Path,
        default=None,
        help=(
            "DEPRECATED: bridge transform for the minimap tracker; prefer "
            "scripts/run_coord_tracker.py, which reads coordinates directly"
        ),
    )
    parser.add_argument(
        "--maps",
        type=Path,
        default=Path("assets/maps"),
        help="Region manifests dir used with --bridge",
    )
    parser.add_argument("--roi", default=None, help="Override ROI x,y,w,h")
    parser.add_argument("--source", choices=("live", "image"), default=None)
    parser.add_argument("--image", type=Path, default=Path("assets/sample_screen.png"))
    parser.add_argument("--output", default=None, help="Monitor output for grim")
    parser.add_argument(
        "--backend",
        default=None,
        help="Capture backend override: auto, grim, mss, bettercam, portal",
    )
    parser.add_argument("--host", default=None, help="WebSocket bind host")
    parser.add_argument("--port", type=int, default=None, help="WebSocket port")
    parser.add_argument("--fps", type=float, default=5.0)
    parser.add_argument("--loops", type=int, default=0, help="Stop after N frames (0 = forever)")
    parser.add_argument("--duration", type=float, default=None, help="Stop after N seconds")
    parser.add_argument("--no-server", action="store_true", help="Track without WebSocket")
    parser.add_argument("--quiet", action="store_true", help="Only print state changes")
    return parser


def make_source(args: argparse.Namespace, config: AppConfig):
    roi_override = parse_region(args.roi) if args.roi else None
    source = args.source or "live"
    if source == "image":
        if roi_override is None:
            if config.calibration is None:
                raise ConfigError("--roi is required for image sources without calibration")
            roi_override = config.calibration.roi_px
        return ImageSource(args.image, roi_override)
    return LiveSource(config, roi_override, args.output, args.backend)


async def run(args: argparse.Namespace) -> int:
    config = AppConfig.load_or_default(args.config)

    calibration = config.calibration
    if args.scale is not None:
        scale = args.scale
    elif calibration is not None:
        scale = calibration.require_scale()
    else:
        raise CalibrationError("no scale_ratio; pass --scale or run calibrate_scale.py")

    matcher = MapMatcher(
        map_image=read_image(args.map),
        scale_ratio=scale,
        mask_inner_radius=config.tracking.mask_inner_radius,
        mask_outer_radius=config.tracking.mask_outer_radius,
    )
    tracker = PositionTracker(matcher, config.tracking)

    source = make_source(args, config)
    host = args.host if args.host is not None else config.server.host
    port = args.port if args.port is not None else config.server.port
    server = None if args.no_server else TrackerServer(host, port)
    bridge = None
    bridge_regions = []
    if args.bridge is not None:
        print(
            "warning: --bridge is deprecated; use scripts/run_coord_tracker.py, "
            "which reads the in-game coordinates directly",
            file=sys.stderr,
            flush=True,
        )
        try:
            bridge = load_bridge(args.bridge)
        except (BridgeError, OSError) as exc:
            raise ConfigError(f"cannot load bridge {args.bridge}: {exc}") from exc
        bridge_regions = load_all_regions(args.maps)
        if not bridge_regions:
            raise ConfigError(f"no region manifests in {args.maps}")
    period = 1.0 / args.fps if args.fps > 0 else 0.2
    deadline = time.monotonic() + args.duration if args.duration else None

    if not args.quiet:
        print(f"map      : {args.map} ({matcher.map_size.width}x{matcher.map_size.height})")
        print(f"source   : {source.description} | roi={source.roi.to_dict()}")
        print(f"scale    : {scale:.4f} | threshold={config.tracking.confidence_threshold:.2f}")
    if server is not None:
        try:
            await server.start()
        except BaseException:
            source.close()
            raise
        if not args.quiet:
            print(f"websocket: ws://{host}:{server.port} (LAN bind: {host != '127.0.0.1'})")
            if host not in ("127.0.0.1", "localhost", "::1"):
                print("warning: WebSocket is reachable from the network")

    last_state: TrackState | None = None
    loops = 0
    capture_failures = 0
    try:
        while True:
            started = time.monotonic()
            try:
                minimap = source.grab()
            except CaptureError as exc:
                # Portal sessions can hiccup for a frame or two; only give up
                # after repeated failures so one timeout does not end the run.
                capture_failures += 1
                print(
                    f"capture error ({capture_failures}/3): {exc}",
                    file=sys.stderr,
                    flush=True,
                )
                if capture_failures >= 3:
                    return 1
                await asyncio.sleep(period)
                continue
            capture_failures = 0
            update = tracker.update(minimap)
            if server is not None:
                payload = update.to_payload()
                if args.region:
                    payload["region"] = args.region
                if bridge is not None and update.has_position:
                    world_x, world_y = bridge.apply(update.x, update.y)
                    fix = resolve_fix(
                        WorldCoordinate(x=world_x, y=world_y, z=0.0), bridge_regions
                    )
                    if fix is not None:
                        payload["x"] = round(fix.x, 1)
                        payload["y"] = round(fix.y, 1)
                        payload["region"] = fix.region
                    else:
                        payload["x"] = None
                        payload["y"] = None
                        payload["state"] = "SEARCHING"
                await server.publish(payload)

            if update.state != last_state or not args.quiet:
                stamp = time.strftime("%H:%M:%S", time.localtime(update.timestamp))
                coords = (
                    f"x={update.x:.1f} y={update.y:.1f}" if update.has_position else "x=- y=-"
                )
                print(
                    f"[{stamp}] {update.state.value:<10} {coords} "
                    f"conf={update.confidence:.3f} stage={update.stage}"
                )
                last_state = update.state

            loops += 1
            if args.loops and loops >= args.loops:
                break
            if deadline is not None and time.monotonic() >= deadline:
                break
            remaining = period - (time.monotonic() - started)
            await asyncio.sleep(max(0.0, remaining))
        return 0
    finally:
        source.close()
        if server is not None:
            await server.stop()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run(args))
    except (
        CalibrationError,
        ConfigError,
        CaptureError,
        GeometryError,
        ImageIOError,
        MatchingError,
        ServerError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
