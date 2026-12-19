"""Start/stop the coordinate tracker from the desktop app or a dev server.

The web UI is a static page; it cannot spawn the Python tracker by itself.
Both hosts therefore expose the same tiny loopback control API
(``/api/tracker/status|start|stop|picker``):

* the Vite dev server (``web/vite-plugin-tracker.mjs``) while developing, and
* the desktop app (``tracker/desktop.py``) which this module backs.

The tracker runs as a child process so a crash in OCR cannot take the window
down, and so a stopped tracker releases its ONNX session memory.
"""

from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .paths import is_frozen, system_env

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_coord_tracker.py"
DEFAULT_PORT = 8765
MAX_LINES = 160
#: How long a stopped child may linger before it is killed outright.
STOP_GRACE_SECONDS = 5.0

_PHASE_LINE = "[HH:MM:SS]"


def _default_python() -> str:
    """Interpreter used for the tracker: the app's own, else the venv."""
    override = os.environ.get("WUWA_PYTHON")
    if override:
        return override
    if is_frozen():
        return sys.executable
    local = ROOT / ".venv" / ("Scripts/python.exe" if sys.platform.startswith("win") else "bin/python")
    if local.is_file():
        return str(local)
    return sys.executable


def port_open(port: int = DEFAULT_PORT, timeout: float = 0.35) -> bool:
    """Whether something already listens on the tracker's WebSocket port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _looks_like_status(line: str) -> bool:
    return line.startswith("[") and "] " in line[:12]


def _hyprctl(args: list[str], timeout: float = 3.0) -> tuple[bool, str, str]:
    import shutil
    import subprocess

    binary = shutil.which("hyprctl")
    if not binary:
        return False, "", ""
    try:
        result = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=system_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, "", ""
    return result.returncode == 0, result.stdout, result.stderr


def _hyprctl_json(args: list[str]) -> object | None:
    ok, stdout, _stderr = _hyprctl([*args, "-j"])
    if not ok:
        return None
    import json

    try:
        return json.loads(stdout)
    except ValueError:
        return None


def move_share_picker() -> dict[str, object]:
    """Move the xdg-desktop-portal share dialog onto the active workspace.

    The portal draws its own window; on Hyprland it can land on another
    workspace, which looks like the tracker did nothing. Mirrors the dev
    server's helper so the button works in the desktop app too.
    """
    if not sys.platform.startswith("linux"):
        return {"ok": False, "reason": "hanya tersedia di Linux"}
    clients = _hyprctl_json(["clients"])
    if not isinstance(clients, list):
        return {"ok": False, "reason": "hyprctl tidak tersedia"}
    picker = next(
        (
            client
            for client in clients
            if isinstance(client, dict)
            and "share-picker" in str(client.get("class", ""))
        ),
        None,
    )
    if picker is None:
        return {"ok": False, "reason": "dialog pemilih window belum terbuka"}
    workspace = _hyprctl_json(["activeworkspace"])
    workspace_id = workspace.get("id") if isinstance(workspace, dict) else None
    if not isinstance(workspace_id, (int, float)):
        return {"ok": False, "reason": "workspace aktif tidak diketahui"}

    # Hyprland 0.5x with Lua config accepts ``hl.dsp.*`` dispatchers.
    ok, _out, _err = _hyprctl(
        ["dispatch", f'hl.dsp.window.move({{class="hyprland-share-picker", workspace={int(workspace_id)}}})']
    )
    if ok:
        return {"ok": True}
    address = picker.get("address", "")
    ok, _out, _err = _hyprctl(
        ["dispatch", f"movetoworkspacesilent {int(workspace_id)},address:{address}"]
    )
    if ok:
        return {"ok": True}
    return {"ok": False, "reason": "gagal memindahkan dialog"}


def reveal_share_picker(tries: int = 40, interval: float = 0.7) -> None:
    """Poll for the portal dialog right after a start, then bring it forward."""
    if not sys.platform.startswith("linux"):
        return

    def loop() -> None:
        for _ in range(tries):
            result = move_share_picker()
            if result.get("ok") or result.get("reason") == "hyprctl tidak tersedia":
                return
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True).start()


class TrackerControl:
    """Owns one tracker child process and reports its phase."""

    def __init__(
        self,
        *,
        python: str | None = None,
        script: Path | None = None,
        port: int = DEFAULT_PORT,
        backend: str = "auto",
        fps: float = 2.0,
        output: str | None = None,
        game_class: str | None = None,
        extra_args: tuple[str, ...] = (),
        env: dict[str, str] | None = None,
        frozen: bool | None = None,
    ) -> None:
        self.frozen = is_frozen() if frozen is None else frozen
        self.python = python or _default_python()
        self.script = script or SCRIPT
        self.port = port
        self.backend = backend
        self.fps = fps
        self.output = output
        self.game_class = game_class
        self.extra_args = extra_args
        self.env = env
        self._lock = threading.Lock()
        self._child: subprocess.Popen[bytes] | None = None
        self._stopping = False
        self._phase = "stopped"
        self._detail = ""
        self._started_at: float | None = None
        self._last_exit: dict[str, Any] | None = None
        self._lines: list[str] = []

    # -- log handling ------------------------------------------------------
    def _push_line(self, raw: str) -> None:
        line = raw.rstrip("\r")
        if not line.strip():
            return
        self._lines.append(line)
        if len(self._lines) > MAX_LINES:
            del self._lines[: len(self._lines) - MAX_LINES]

        if _looks_like_status(line) or "websocket: ws://" in line:
            self._phase = "running"
            self._detail = line
        elif (
            "Pilih window Wuthering Waves" in line
            or "pilihan window tersimpan" in line
        ):
            self._phase = "waiting-window"
            self._detail = "Pilih window Wuthering Waves di dialog share screen."
        elif "Membuka portal ScreenCast" in line:
            self._phase = "starting"
            self._detail = line
        elif (
            "capture error" in line
            or "read error" in line
            or line.startswith("error:")
            or "Traceback" in line
            or "portal did not respond within" in line
        ):
            self._phase = "error"
            self._detail = line
        elif self._phase == "stopped":
            self._detail = line

    def _ingest(self, chunk: bytes) -> None:
        for line in chunk.decode("utf-8", errors="replace").split("\n"):
            self._push_line(line)

    def _pump(self, stream: Any) -> None:
        try:
            for chunk in iter(lambda: stream.readline(), b""):
                self._ingest(chunk)
        except (OSError, ValueError):
            return

    # -- lifecycle ---------------------------------------------------------
    def _command(self) -> list[str]:
        """Argv prefix that starts the tracker.

        In a source checkout it runs ``run_coord_tracker.py`` with the venv
        interpreter. A frozen bundle re-invokes its own executable with
        ``--run-tracker``, which the entry point dispatches to the same script.
        """
        if self.frozen:
            return [sys.executable, "--run-tracker"]
        return [self.python, str(self.script)]

    def _args(self) -> list[str]:
        args = [
            "--backend",
            self.backend,
            "--fps",
            str(self.fps),
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
        ]
        if self.output:
            args += ["--output", self.output]
        if self.game_class:
            args += ["--game-class", self.game_class]
        args += list(self.extra_args)
        return args

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._child is not None and self._child.poll() is None:
                return {"ok": True}
            if not Path(self.python).exists() and os.sep in self.python:
                self._phase = "error"
                self._detail = f"Python tidak ditemukan: {self.python}"
                return {"ok": False, "error": self._detail}
            if not self.frozen and not Path(self.script).is_file():
                self._phase = "error"
                self._detail = f"Tracker script tidak ditemukan: {self.script}"
                return {"ok": False, "error": self._detail}

            env = {**os.environ, "PYTHONUNBUFFERED": "1"}
            if self.env:
                env.update(self.env)
            self._lines.clear()
            self._phase = "starting"
            self._detail = "Menyalakan tracker…"
            self._last_exit = None
            self._started_at = time.time()
            self._stopping = False
            try:
                child = subprocess.Popen(
                    [*self._command(), *self._args()],
                    cwd=str(Path.home() if self.frozen else ROOT),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
            except OSError as exc:
                self._phase = "error"
                self._detail = str(exc)
                return {"ok": False, "error": self._detail}
            self._child = child
            for stream in (child.stdout, child.stderr):
                if stream is not None:
                    threading.Thread(
                        target=self._pump, args=(stream,), daemon=True
                    ).start()
            threading.Thread(
                target=self._watch, args=(child,), daemon=True
            ).start()
            reveal_share_picker()
            return {"ok": True}

    def _watch(self, child: subprocess.Popen[bytes]) -> None:
        code = child.wait()
        with self._lock:
            if self._child is not child:
                return
            self._last_exit = {
                "code": code,
                "signal": None,
                "at": time.time(),
            }
            if not self._stopping and self._phase not in ("error",):
                self._phase = "error" if code not in (0, None) else "stopped"
                if not self._detail or code not in (0, None):
                    self._detail = f"Tracker berhenti (exit {code})."
            self._stopping = False

    def stop(self) -> dict[str, Any]:
        with self._lock:
            child = self._child
            if child is None or child.poll() is not None:
                self._phase = "stopped"
                return {"ok": True}
            self._stopping = True
            self._phase = "stopping"
            self._detail = "Menutup capture dan koneksi WebSocket…"
        with contextlib.suppress(OSError):
            child.terminate()

        def kill_later() -> None:
            time.sleep(STOP_GRACE_SECONDS)
            if child.poll() is None:
                with contextlib.suppress(OSError):
                    child.kill()

        threading.Thread(target=kill_later, daemon=True).start()
        return {"ok": True}

    def shutdown(self) -> None:
        """Stop the tracker and wait for it, for app exit."""
        self.stop()
        child = self._child
        if child is not None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                child.wait(timeout=STOP_GRACE_SECONDS)

    # -- status ------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        child = self._child
        alive = child is not None and child.poll() is None
        external = not alive and port_open(self.port)
        if alive:
            phase = self._phase
        elif external:
            phase = "running"
        elif self._phase == "stopping":
            phase = "stopped"
        else:
            phase = self._phase
        detail = self._detail
        if not alive and external:
            detail = f"Tracker lain sudah aktif di port {self.port} (dijalankan di luar aplikasi)."
        return {
            "control": True,
            "available": True,
            "running": alive or external,
            "owned": alive,
            "external": external,
            "phase": phase,
            "detail": detail,
            "pid": child.pid if alive and child is not None else None,
            "startedAt": self._started_at if alive else None,
            "lastExit": self._last_exit,
            "logTail": list(self._lines[-14:]),
        }


__all__ = ["DEFAULT_PORT", "ROOT", "SCRIPT", "TrackerControl", "port_open"]
