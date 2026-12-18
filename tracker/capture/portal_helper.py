#!/usr/bin/env python3
"""Window capture helper for the xdg-desktop-portal ScreenCast API.

This process deliberately runs outside the project virtualenv: it needs the
system ``dbus`` module and GStreamer's ``pipewiresrc`` introspection, which are
not part of the Python package dependencies.

It is started by :class:`tracker.capture.portal_backend.PortalBackend` and
speaks a tiny binary protocol on stdout:

* request (stdin, one JSON object per line):
  ``{"cmd": "grab", "crop": [x, y, w, h] | null}``
* response (stdout):
  ``<16-byte header: width, height, sequence><width*height*3 BGR bytes>``
  A zero-width header is followed by a UTF-8 error line.

Logs and the selected window size are emitted as JSON lines on stderr.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path

import dbus
import dbus.mainloop.glib
import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstVideo", "1.0")
from gi.repository import GLib, Gst, GstVideo  # noqa: E402

PROTOCOL_PATH = Path(__file__).with_name("portal_protocol.py")
_spec = importlib.util.spec_from_file_location("wuwa_portal_protocol", PROTOCOL_PATH)
if _spec is None or _spec.loader is None:  # pragma: no cover - broken install
    raise SystemExit(f"cannot load {PROTOCOL_PATH}")
protocol = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(protocol)
encode_header = protocol.encode_header
crop_bgr = protocol.crop_bgr
pipeline_description = protocol.pipeline_description

PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SCREENCAST_IFACE = "org.freedesktop.portal.ScreenCast"


def log(**payload: object) -> None:
    payload.setdefault("event", "log")
    print(json.dumps(payload, ensure_ascii=False), file=sys.stderr, flush=True)


def load_token(path: Path) -> str | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    token = data.get("restore_token")
    return token if isinstance(token, str) and token else None


def save_token(path: Path, token: str | None) -> None:
    if not token:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"restore_token": token}, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        log(message=f"could not save portal token: {exc}")


class PortalSession:
    """Thin wrapper around the ScreenCast portal request/response dance."""

    def __init__(self, bus: dbus.Bus) -> None:
        self._bus = bus
        self._portal = bus.get_object(PORTAL_BUS, PORTAL_PATH)
        self._screencast = dbus.Interface(self._portal, SCREENCAST_IFACE)
        self._sender = bus.get_unique_name()[1:].replace(".", "_")
        self._counter = 0

    def _request(self, label: str, call, options: dict) -> dict:
        self._counter += 1
        token = f"wuwa_{os.getpid()}_{self._counter}"
        options = dict(options)
        options["handle_token"] = token
        path = f"/org/freedesktop/portal/desktop/request/{self._sender}/{token}"
        loop = GLib.MainLoop()
        state: dict = {}

        def on_response(response, results):
            state["response"] = int(response)
            state["results"] = results
            loop.quit()

        def on_timeout():
            state["timeout"] = True
            loop.quit()
            return False

        self._bus.add_signal_receiver(
            on_response,
            signal_name="Response",
            dbus_interface="org.freedesktop.portal.Request",
            path=path,
        )
        returned = call(options)
        if str(returned) != path:
            log(message=f"portal request path changed: {returned} (expected {path})")
        timeout_id = GLib.timeout_add_seconds(300, on_timeout)
        loop.run()
        GLib.source_remove(timeout_id)
        if state.get("timeout"):
            raise RuntimeError(f"portal {label} timed out")
        if state.get("response") != 0:
            raise RuntimeError(f"portal {label} was cancelled or denied")
        return state["results"]

    def create(self) -> str:
        result = self._request(
            "CreateSession",
            self._screencast.CreateSession,
            {"session_handle_token": f"wuwa_session_{os.getpid()}"},
        )
        return str(result["session_handle"])

    def select_window(self, session: str, restore_token: str | None) -> None:
        options = {
            "types": dbus.UInt32(2),  # 2 = window
            "multiple": False,
            "cursor_mode": dbus.UInt32(1),  # hidden
            # 2 = persist until the user revokes it, so the portal returns a
            # restore_token and later runs skip the window picker.
            "persist_mode": dbus.UInt32(2),
        }
        if restore_token:
            options["restore_token"] = restore_token
        self._request(
            "SelectSources",
            lambda opts: self._screencast.SelectSources(session, opts),
            options,
        )

    def start(self, session: str) -> tuple[int, int, int, str | None]:
        result = self._request(
            "Start",
            lambda opts: self._screencast.Start(session, "", opts),
            {},
        )
        streams = result.get("streams") or []
        if not streams:
            raise RuntimeError("portal returned no window stream")
        node_id, props = streams[0]
        size = props.get("size")
        if size is None:
            raise RuntimeError("portal stream did not report a size")
        width, height = int(size[0]), int(size[1])
        token = result.get("restore_token")
        return int(node_id), width, height, str(token) if token else None

    def open_pipewire(self, session: str) -> int:
        fd = self._screencast.OpenPipeWireRemote(session, {})
        return int(fd.take())


def build_pipeline(
    node_id: int,
    fd: int,
    fps: int = protocol.DEFAULT_CAPTURE_FPS,
    *,
    frame_size: tuple[int, int] | None = None,
    crop: tuple[int, int, int, int] | None = None,
) -> Gst.Pipeline:
    # Cap the stream at ``fps`` before the colour conversion: the tracker polls
    # at ~2 Hz, so converting/copying 60-144 source frames per second was pure
    # wasted CPU and memory bandwidth. The optional ``videocrop`` keeps only
    # the HUD band, so the pipe carries ~100 KB per frame instead of 11 MB.
    pipeline = Gst.parse_launch(
        pipeline_description(node_id, fd, fps, frame_size=frame_size, crop=crop)
    )
    if not isinstance(pipeline, Gst.Pipeline):  # pragma: no cover - parse failure
        raise RuntimeError("could not create GStreamer pipeline")
    return pipeline


class FrameState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.sequence = 0
        self.frame: tuple[int, int, bytes] | None = None

    def update(self, width: int, height: int, data: bytes) -> None:
        with self.lock:
            self.sequence += 1
            self.frame = (width, height, data)

    def latest(self) -> tuple[int, int, bytes, int]:
        with self.lock:
            frame = self.frame
            sequence = self.sequence
        if frame is None:
            raise RuntimeError("no frame has arrived yet")
        width, height, data = frame
        return width, height, data, sequence


def write_error(message: str) -> None:
    sys.stdout.buffer.write(encode_header(0, 0, 0))
    sys.stdout.buffer.write((message + "\n").encode("utf-8", errors="replace"))
    sys.stdout.buffer.flush()


def write_frame(width: int, height: int, sequence: int, data: bytes) -> None:
    sys.stdout.buffer.write(encode_header(width, height, sequence))
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def command_loop(frames: FrameState, loop: GLib.MainLoop, pipeline: Gst.Pipeline) -> None:
    for raw_line in sys.stdin.buffer:
        try:
            command = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            write_error(f"invalid command: {raw_line!r}")
            continue
        action = command.get("cmd")
        if action == "close":
            GLib.idle_add(loop.quit)
            return
        if action != "grab":
            write_error(f"unknown command: {action!r}")
            continue
        crop = command.get("crop")
        try:
            width, height, data, sequence = frames.latest()
            if crop is not None:
                if not isinstance(crop, (list, tuple)) or len(crop) != 4:
                    raise ValueError(f"invalid crop: {crop!r}")
                pixels, crop_width, crop_height = crop_bgr(
                    data, width, height, tuple(crop)
                )
            else:
                pixels, crop_width, crop_height = data, width, height
            write_frame(crop_width, crop_height, sequence, pixels)
        except Exception as exc:  # noqa: BLE001 - report every failure to the parent
            write_error(str(exc))
    # The parent closes stdin when it exits (including SIGTERM), so EOF is the
    # signal to tear the pipeline down instead of leaking an orphan process.
    GLib.idle_add(loop.quit)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token-file", type=Path, default=None)
    parser.add_argument("--cursor", action="store_true", help="include the pointer in frames")
    parser.add_argument(
        "--fps",
        type=int,
        default=protocol.DEFAULT_CAPTURE_FPS,
        help="Capture rate cap for the pipeline (default: 5)",
    )
    args = parser.parse_args(argv)

    token_path = args.token_file or (
        Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        / "wuwa-live-map"
        / "portal.json"
    )

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    Gst.init(None)
    bus = dbus.SessionBus()
    session_api = PortalSession(bus)

    log(message="Membuka portal ScreenCast...")
    session = session_api.create()
    token = load_token(token_path)
    if token:
        log(message="Mencoba memakai pilihan window tersimpan (restore token)...")
    else:
        log(message="Pilih window Wuthering Waves di dialog yang muncul...")
    session_api.select_window(session, token)
    node_id, width, height, restore_token = session_api.start(session)
    save_token(token_path, restore_token)
    if not restore_token:
        log(message="Portal tidak memberi restore_token; dialog pilih window akan muncul lagi.")
    log(message=f"Window {width}x{height} terhubung (node {node_id}).")

    fd = session_api.open_pipewire(session)
    # Crop the HUD band inside GStreamer so the pipe only carries the small
    # strip the tracker reads (a few dozen KB instead of the whole window).
    band = protocol.hud_band((width, height))
    pipeline = build_pipeline(
        node_id, fd, args.fps, frame_size=(width, height), crop=band
    )
    frames = FrameState()

    appsink = pipeline.get_by_name("sink")
    if appsink is None:  # pragma: no cover - parse failure
        raise RuntimeError("GStreamer appsink is missing")

    def on_sample(sink):
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        buffer = sample.get_buffer()
        caps = sample.get_caps()
        if caps is None:
            return Gst.FlowReturn.OK
        structure = caps.get_structure(0)
        frame_width = int(structure.get_value("width"))
        frame_height = int(structure.get_value("height"))
        # videocrop/videoconvert can pad each row (stride != width*3); read the
        # real stride from the video meta so the pixels are repacked tightly.
        stride = frame_width * 3
        meta = GstVideo.buffer_get_video_meta(buffer)
        if meta is not None and meta.n_planes >= 1:
            stride = int(meta.stride[0])
        ok, mapinfo = buffer.map(Gst.MapFlags.READ)
        if not ok:
            return Gst.FlowReturn.OK
        try:
            data = bytes(mapinfo.data)
        finally:
            buffer.unmap(mapinfo)
        row_bytes = frame_width * 3
        if stride != row_bytes:
            if len(data) < stride * frame_height:
                log(message=f"short frame {len(data)} (stride {stride} x {frame_height})")
                return Gst.FlowReturn.OK
            data = b"".join(
                data[row * stride : row * stride + row_bytes]
                for row in range(frame_height)
            )
        expected = row_bytes * frame_height
        if len(data) != expected:
            log(message=f"unexpected frame size {len(data)} (expected {expected})")
            return Gst.FlowReturn.OK
        frames.update(frame_width, frame_height, data)
        return Gst.FlowReturn.OK

    appsink.set_property("emit-signals", True)
    appsink.connect("new-sample", on_sample)

    loop = GLib.MainLoop()

    def on_bus_message(_bus, message):
        if message.type in (Gst.MessageType.ERROR, Gst.MessageType.EOS):
            if message.type == Gst.MessageType.ERROR:
                error, debug = message.parse_error()
                log(message=f"GStreamer error: {error.message}", detail=debug)
            else:
                log(message="GStreamer stream ended")
            loop.quit()
        return True

    bus_watch = pipeline.get_bus()
    bus_watch.add_signal_watch()
    bus_watch.connect("message", on_bus_message)
    pipeline.set_state(Gst.State.PLAYING)

    # Wait briefly for the first frame so the first grab cannot race startup.
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        with frames.lock:
            if frames.frame is not None:
                break
        GLib.MainContext.default().iteration(False)
        time.sleep(0.02)
    with frames.lock:
        first = frames.frame
    if first is None:
        log(event="error", message="no frame received from the selected window")
        pipeline.set_state(Gst.State.NULL)
        return 1
    first_width, first_height, _ = first
    log(
        event="ready",
        width=width,
        height=height,
        band=list(band),
        node=node_id,
    )

    commands = threading.Thread(
        target=command_loop, args=(frames, loop, pipeline), daemon=True
    )
    commands.start()
    try:
        loop.run()
    finally:
        pipeline.set_state(Gst.State.NULL)
        sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - the parent needs a readable reason
        log(event="error", message=str(exc))
        raise SystemExit(1) from exc
