"""Window capture through xdg-desktop-portal + PipeWire.

This backend captures a *window* instead of the active monitor, so the game
keeps producing frames while the user switches workspaces. The heavy lifting
lives in ``portal_helper.py``, which must run on an interpreter that provides
``dbus`` and GStreamer's ``pipewiresrc`` (normally the system Python).

The first run opens the desktop share picker. Select the game window; a restore
token is stored in ``~/.config/wuwa-live-map/portal.json`` so later runs can
skip the picker when the portal allows it.
"""

from __future__ import annotations

import functools
import json
import os
import select
import shutil
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

import numpy as np

from ..geometry import Region, Size
from ..paths import system_env
from .base import CaptureBackend, CaptureError, CaptureFrame, timestamp
from .portal_protocol import HEADER_SIZE, decode_header

HELPER_PATH = Path(__file__).with_name("portal_helper.py")
PYTHON_ENV = "WUWA_PORTAL_PYTHON"
TOKEN_ENV = "WUWA_PORTAL_TOKEN_FILE"
DEFAULT_STARTUP_TIMEOUT = 180.0
DEFAULT_GRAB_TIMEOUT = 5.0
INSTALL_HINT = (
    "install xdg-desktop-portal (Hyprland/GNOME/KDE), PipeWire and GStreamer "
    "pipewiresrc, plus system python-dbus/python-gobject; "
    "on Arch: sudo pacman -S xdg-desktop-portal-hyprland pipewire gst-plugin-pipewire "
    "gst-plugins-base python-dbus python-gobject"
)


def default_token_file() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "wuwa-live-map" / "portal.json"


def _python_can_run_helper(candidate: str) -> bool:
    try:
        result = subprocess.run(
            [
                candidate,
                "-c",
                "import dbus, gi; gi.require_version('Gst', '1.0'); "
                "from gi.repository import Gst",
            ],
            capture_output=True,
            timeout=10,
            check=False,
            env=system_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


@functools.lru_cache(maxsize=1)
def _find_helper_python() -> str | None:
    """Locate a system interpreter that can run the portal helper."""
    candidates: list[str] = []
    override = os.environ.get(PYTHON_ENV)
    if override:
        candidates.append(override)
    candidates.extend(["/usr/bin/python3", shutil.which("python3") or ""])
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        if _python_can_run_helper(candidate):
            return candidate
    return None


class PortalBackend(CaptureBackend):
    """Capture a user-selected window via the desktop portal."""

    name = "portal"
    supports_region = True

    def __init__(
        self,
        output: str | None = None,
        token_file: str | Path | None = None,
        startup_timeout: float = DEFAULT_STARTUP_TIMEOUT,
        grab_timeout: float = DEFAULT_GRAB_TIMEOUT,
    ) -> None:
        super().__init__()
        # ``output`` is accepted for CLI compatibility; the portal picks a
        # window through its own dialog instead of a monitor name.
        self.requested_output = output
        self.token_file = Path(token_file) if token_file else default_token_file()
        self.startup_timeout = startup_timeout
        self.grab_timeout = grab_timeout
        self._process: subprocess.Popen[bytes] | None = None
        self._ready = threading.Event()
        self._stderr_thread: threading.Thread | None = None
        self._size: Size | None = None
        self._band: tuple[int, int, int, int] | None = None
        self._error: str | None = None
        self._log_tail: list[str] = []

    @classmethod
    def is_available(cls) -> bool:
        if not sys.platform.startswith("linux"):
            return False
        has_bus = bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS")) or Path(
            f"/run/user/{os.getuid()}/bus"
        ).exists()
        return has_bus and _find_helper_python() is not None and HELPER_PATH.exists()

    def start(self) -> None:
        if self._started:
            return
        python = _find_helper_python()
        if python is None:
            raise CaptureError(
                f"portal capture needs a system Python with dbus and GStreamer; {INSTALL_HINT}"
            )
        command = [python, str(HELPER_PATH), "--token-file", str(self.token_file)]
        try:
            self._process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                env={**system_env(), "PYTHONUNBUFFERED": "1"},
            )
        except OSError as exc:
            raise CaptureError(f"cannot start portal helper: {exc}") from exc

        self._ready.clear()
        self._size = None
        self._error = None
        self._log_tail.clear()
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stderr_thread.start()

        if not self._ready.wait(self.startup_timeout):
            self.stop()
            raise CaptureError(
                f"portal did not respond within {self.startup_timeout:.0f}s; "
                "select the game window in the share dialog"
            )
        if self._error is not None:
            message = self._error
            self.stop()
            raise CaptureError(f"portal capture failed: {message}")
        if self._size is None:
            self.stop()
            raise CaptureError("portal did not report the selected window size")
        super().start()

    def _read_stderr(self) -> None:
        process = self._process
        if process is None or process.stderr is None:
            return
        try:
            for raw_line in iter(process.stderr.readline, b""):
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except ValueError:
                    self._log_tail.append(line)
                    print(f"portal: {line}", file=sys.stderr, flush=True)
                    continue
                event = str(payload.get("event", "log"))
                message = str(payload.get("message", "")).strip()
                if event == "ready":
                    try:
                        self._size = Size(int(payload["width"]), int(payload["height"]))
                        band = payload.get("band")
                        if isinstance(band, (list, tuple)) and len(band) == 4:
                            self._band = tuple(int(value) for value in band)
                    except (KeyError, TypeError, ValueError):
                        self._error = f"invalid ready message: {payload!r}"
                        print(f"portal: {self._error}", file=sys.stderr, flush=True)
                        self._ready.set()
                        return
                    self._ready.set()
                elif event == "error":
                    self._error = message or "unknown portal error"
                    print(f"portal: {self._error}", file=sys.stderr, flush=True)
                    self._ready.set()
                else:
                    if message:
                        self._log_tail.append(message)
                        print(f"portal: {message}", file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass
        finally:
            if not self._ready.is_set():
                if self._error is None:
                    code = process.poll()
                    detail = self._log_tail[-1] if self._log_tail else "helper exited"
                    self._error = f"{detail} (exit code {code})"
                self._ready.set()

    def _send(self, payload: dict) -> None:
        process = self._process
        if process is None or process.stdin is None:
            raise CaptureError("portal helper is not running")
        if process.poll() is not None:
            raise CaptureError(self._process_error())
        line = json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\n"
        try:
            process.stdin.write(line)
            process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise CaptureError(self._process_error()) from exc

    def _process_error(self) -> str:
        if self._error:
            return f"portal capture failed: {self._error}"
        detail = self._log_tail[-1] if self._log_tail else "helper stopped unexpectedly"
        return f"portal capture failed: {detail}"

    def _read_exact(self, count: int, timeout: float) -> bytes:
        process = self._process
        if process is None or process.stdout is None:
            raise CaptureError("portal helper is not running")
        fd = process.stdout.fileno()
        chunks: list[bytes] = []
        remaining = count
        deadline = time.monotonic() + timeout
        while remaining > 0:
            wait = deadline - time.monotonic()
            if wait <= 0:
                raise CaptureError(f"portal frame timed out after {timeout:.1f}s")
            readable, _, _ = select.select([fd], [], [], wait)
            if not readable:
                raise CaptureError(f"portal frame timed out after {timeout:.1f}s")
            chunk = os.read(fd, remaining)
            if not chunk:
                raise CaptureError(self._process_error())
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _read_error_line(self, timeout: float) -> str:
        buffer = bytearray()
        deadline = time.monotonic() + timeout
        while len(buffer) < 4096:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            byte = self._read_exact(1, remaining)
            if byte == b"\n":
                break
            buffer.extend(byte)
        return buffer.decode("utf-8", errors="replace").strip()

    @property
    def band(self) -> tuple[int, int, int, int] | None:
        """``(x, y, w, h)`` of the HUD band inside the captured window."""
        return self._band

    def _relative_crop(self, region: Region | None) -> list[int] | None:
        """Translate a window-space ``region`` into a crop of the helper's band.

        The helper only streams the HUD band (``self._band``), so a request for
        that whole band needs no crop at all, and anything else is expressed
        relative to the band's origin.
        """
        if region is None:
            return None
        band = self._band
        if band is None:
            return [region.x, region.y, region.width, region.height]
        band_x, band_y, band_w, band_h = band
        if (
            region.x == band_x
            and region.y == band_y
            and region.width == band_w
            and region.height == band_h
        ):
            return None
        return [
            region.x - band_x,
            region.y - band_y,
            region.width,
            region.height,
        ]

    def grab(self, region: Region | None = None) -> CaptureFrame:
        self._ensure_started()
        if region is not None:
            self.validate_region(region)
        self._send({"cmd": "grab", "crop": self._relative_crop(region)})
        width, height, sequence = decode_header(
            self._read_exact(HEADER_SIZE, self.grab_timeout)
        )
        if width == 0 or height == 0:
            message = self._read_error_line(self.grab_timeout)
            raise CaptureError(f"portal capture failed: {message or 'unknown error'}")
        expected = width * height * 3
        payload = self._read_exact(expected, self.grab_timeout)
        image = np.frombuffer(payload, dtype=np.uint8).reshape((height, width, 3)).copy()
        return CaptureFrame(
            image=image,
            timestamp=timestamp(),
            region=region,
            sequence=int(sequence),
        )

    def screen_size(self) -> Size:
        self._ensure_started()
        if self._size is None:
            raise CaptureError("portal window size is unknown")
        return self._size

    def stop(self) -> None:
        process = self._process
        if process is not None:
            try:
                if process.stdin is not None and process.poll() is None:
                    process.stdin.write(b'{"cmd":"close"}\n')
                    process.stdin.flush()
            except (BrokenPipeError, OSError):
                pass
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2.0)
            for stream in (process.stdin, process.stdout, process.stderr):
                with suppress(AttributeError, OSError):
                    stream.close()  # type: ignore[union-attr]
            self._process = None
        if self._stderr_thread is not None:
            self._stderr_thread.join(timeout=1.0)
            self._stderr_thread = None
        self._size = None
        self._ready.clear()
        super().stop()
