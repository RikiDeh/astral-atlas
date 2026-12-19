"""wlroots/Wayland capture via ``grim`` (prioritized on Hyprland/Sway).

``grim`` writes PPM to stdout, which avoids temporary files and decodes
directly through OpenCV. Each grab spawns ``grim``; at the 5 FPS target the
process overhead is acceptable and keeps the implementation dependency-free.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import cv2
import numpy as np

from ..geometry import Region, Size
from ..paths import system_env
from .base import CaptureBackend, CaptureError, CaptureFrame, timestamp


class GrimBackend(CaptureBackend):
    name = "grim"
    supports_region = True

    def __init__(self, output: str | None = None, timeout: float = 5.0) -> None:
        super().__init__()
        self.requested_output = output
        self.timeout = timeout
        self._binary = shutil.which("grim") or "grim"
        self._output: str | None = None
        self._origin: tuple[int, int] = (0, 0)

    @classmethod
    def is_available(cls) -> bool:
        if not sys.platform.startswith("linux"):
            return False
        if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland"):
            return False
        return shutil.which("grim") is not None

    def start(self) -> None:
        if self._started:
            return
        if not self.is_available():
            raise CaptureError(
                "grim backend requires a Wayland session with the 'grim' binary installed"
            )
        monitor = self._detect_monitor()
        if monitor is not None:
            name, origin_x, origin_y = monitor
            self._output = self.requested_output or name
            self._origin = (origin_x, origin_y)
        else:
            self._output = self.requested_output
            self._origin = (0, 0)
        super().start()

    def stop(self) -> None:
        super().stop()
        self._output = None
        self._origin = (0, 0)

    def select_output(self, name: str | None) -> bool:
        """Retarget capture to monitor ``name`` (``None`` = the focused one).

        Returns ``True`` when the target changed, so callers can rebind
        anything that depends on the monitor's resolution.
        """
        monitors = self._hyprland_monitors()
        target = None
        if name:
            target = next(
                (monitor for monitor in monitors if monitor.get("name") == name),
                None,
            )
        if target is None:
            target = next((monitor for monitor in monitors if monitor.get("focused")), None)
        if target is None:
            return False
        new_name = target.get("name")
        if not isinstance(new_name, str) or not new_name:
            return False
        new_origin = (int(target.get("x", 0)), int(target.get("y", 0)))
        width = int(target.get("width", 0) or 0)
        height = int(target.get("height", 0) or 0)
        new_size = Size(width, height) if width > 0 and height > 0 else None
        if (
            new_name == self._output
            and new_origin == self._origin
            and (new_size is None or new_size == self._screen_size)
        ):
            return False
        self._output = new_name
        self._origin = new_origin
        self._screen_size = new_size
        # Keep the explicit request in sync so a later start() does not snap
        # back to the focused monitor.
        self.requested_output = new_name
        return True

    def _hyprland_monitors(self) -> list[dict]:
        hyprctl = shutil.which("hyprctl")
        if not hyprctl or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            return []
        try:
            result = subprocess.run(
                [hyprctl, "monitors", "-j"],
                capture_output=True,
                text=True,
                timeout=self.timeout,
                env=system_env(),
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        if result.returncode != 0:
            return []
        try:
            monitors = json.loads(result.stdout)
        except json.JSONDecodeError:
            return []
        return monitors if isinstance(monitors, list) else []

    def _detect_monitor(self) -> tuple[str, int, int] | None:
        """Return (monitor name, layout x, layout y) for origin math."""
        monitors = self._hyprland_monitors()
        if not monitors:
            return None
        selected = None
        if self.requested_output:
            selected = next(
                (monitor for monitor in monitors if monitor.get("name") == self.requested_output),
                None,
            )
        if selected is None:
            selected = next((monitor for monitor in monitors if monitor.get("focused")), None)
        if selected is None:
            return None
        name = selected.get("name")
        if not isinstance(name, str):
            return None
        return name, int(selected.get("x", 0)), int(selected.get("y", 0))

    def _build_command(self, region: Region | None) -> list[str]:
        cmd = [self._binary, "-t", "ppm"]
        if region is not None:
            # grim rejects -o and -g together, so region grabs use layout
            # coordinates. Add the monitor origin for multi-head layouts.
            global_x = self._origin[0] + region.x
            global_y = self._origin[1] + region.y
            cmd += ["-g", f"{global_x},{global_y} {region.width}x{region.height}"]
        elif self._output:
            cmd += ["-o", self._output]
        cmd.append("-")
        return cmd

    def grab(self, region: Region | None = None) -> CaptureFrame:
        self._ensure_started()
        if region is not None:
            # Validate against the capture surface before paying for a spawn.
            self.validate_region(region)
        command = self._build_command(region)
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                timeout=self.timeout,
                check=False,
                env=system_env(),
            )
        except FileNotFoundError as exc:
            raise CaptureError(f"grim binary not found: {self._binary}") from exc
        except subprocess.TimeoutExpired as exc:
            raise CaptureError(
                f"grim timed out after {self.timeout:.1f}s (is the compositor responsive?)"
            ) from exc
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace").strip()
            raise CaptureError(f"grim failed ({result.returncode}): {stderr or 'unknown error'}")
        buffer = np.frombuffer(result.stdout, dtype=np.uint8)
        if buffer.size == 0:
            raise CaptureError("grim returned an empty frame")
        image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
        if image is None:
            raise CaptureError("grim returned data that OpenCV could not decode")
        frame = CaptureFrame(image=image, timestamp=timestamp(), region=region)
        if region is None:
            self._screen_size = frame.size
        return frame

    def screen_size(self) -> Size:
        self._ensure_started()
        if self._screen_size is None:
            self._screen_size = self.grab(None).size
        return self._screen_size

    @property
    def output(self) -> str | None:
        return self._output
