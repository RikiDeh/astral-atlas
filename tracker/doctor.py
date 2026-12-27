"""Runtime diagnostics for Linux installs (``Astral Atlas --doctor``).

The doctor never touches the game process. It only inspects the local
session, available binaries/modules and bundled data, then prints a short
checklist with distro-specific package hints for anything missing.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from . import __version__
from .paths import data_path, is_frozen, system_env

DISTRO_PACKAGES: dict[str, dict[str, tuple[str, ...]]] = {
    "arch": {
        "window": ("webkit2gtk-4.1", "python-gobject"),
        "grim": ("grim",),
        "portal": (
            "xdg-desktop-portal-hyprland",
            "pipewire",
            "gst-plugin-pipewire",
            "gst-plugins-base",
            "python-dbus",
            "python-gobject",
        ),
    },
    "debian": {
        "window": ("gir1.2-webkit2-4.1", "python3-gi"),
        "grim": ("grim",),
        "portal": (
            "xdg-desktop-portal",
            "pipewire",
            "gstreamer1.0-pipewire",
            "python3-dbus",
            "python3-gi",
        ),
    },
    "fedora": {
        "window": ("webkit2gtk4.1", "python3-gobject"),
        "grim": ("grim",),
        "portal": (
            "xdg-desktop-portal",
            "pipewire",
            "pipewire-gstreamer",
            "python3-dbus",
            "python3-gobject",
        ),
    },
    "suse": {
        "window": ("webkit2gtk4.1", "python3-gobject-Gtk"),
        "grim": ("grim",),
        "portal": (
            "xdg-desktop-portal",
            "pipewire",
            "gstreamer-plugins-pipewire",
            "python3-dbus-python",
            "python3-gobject",
        ),
    },
}

DISTRO_MANAGERS = {
    "arch": "sudo pacman -S --needed",
    "debian": "sudo apt install",
    "fedora": "sudo dnf install",
    "suse": "sudo zypper install",
}

DISTRO_ALIASES = (
    ("arch", ("arch", "cachyos", "manjaro", "endeavouros", "garuda")),
    ("debian", ("debian", "ubuntu", "linuxmint", "pop", "elementary", "kali")),
    ("fedora", ("fedora", "rhel", "centos", "rocky", "alma")),
    ("suse", ("suse", "opensuse", "sles")),
)


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # "ok" | "warn" | "fail"
    detail: str


def read_os_release(path: Path = Path("/etc/os-release")) -> dict[str, str]:
    """Parse the handful of fields used for distro identification."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def distro_family(info: dict[str, str] | None = None) -> str:
    """Map ``ID``/``ID_LIKE`` to one of the package-hint families."""
    release = read_os_release() if info is None else info
    tokens = f"{release.get('ID', '')} {release.get('ID_LIKE', '')}".lower()
    for family, aliases in DISTRO_ALIASES:
        if any(alias in tokens for alias in aliases):
            return family
    return "other"


def package_hint(kind: str, info: dict[str, str] | None = None) -> str:
    """Return an install command hint for ``window``, ``grim`` or ``portal``."""
    release = read_os_release() if info is None else info
    family = distro_family(release)
    packages = DISTRO_PACKAGES.get(family, {}).get(kind)
    if packages:
        manager = DISTRO_MANAGERS[family]
        return f"{manager} {' '.join(packages)}"
    return {
        "window": "pasang WebKitGTK 4.1 + PyGObject (nama paket berbeda per distro)",
        "grim": "pasang paket grim dari repo distro",
        "portal": "pasang xdg-desktop-portal, PipeWire, GStreamer pipewiresrc, dbus + PyGObject",
    }.get(kind, "pasang dependensi sistem yang sesuai")


def ensure_webkit_available() -> bool:
    """Make ``gi`` importable for pywebview's GTK backend on Linux.

    ``pywebview`` uses WebKitGTK through PyGObject, which distros ship in the
    system ``site-packages`` rather than the project venv. Appending the system
    directory keeps the venv's own packages first and is a no-op when the venv
    already has PyGObject (or on Windows/macOS, where pywebview does not use gi).
    """
    if not sys.platform.startswith("linux"):
        return True
    try:
        import gi  # noqa: F401
        return True
    except ImportError:
        pass
    candidates: list[Path] = []
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    for base in ("/usr/lib", "/usr/local/lib", "/usr/lib64"):
        candidates.append(Path(base) / version / "site-packages")
        candidates.append(Path(base) / "python3" / "dist-packages")
    for candidate in candidates:
        if (candidate / "gi").is_dir() and str(candidate) not in sys.path:
            sys.path.append(str(candidate))
            break
    try:
        import gi  # noqa: F401
    except ImportError:
        return False
    return True


def window_helper_path() -> Path:
    return data_path("tracker", "window_helper.py")


def system_python_candidates() -> list[str]:
    """Interpreters that may own the distro's PyGObject/WebKitGTK bindings."""
    raw: list[str] = []
    override = os.environ.get("WUWA_WINDOW_PYTHON")
    if override:
        raw.append(override)
    raw.extend(["python3", "/usr/bin/python3"])
    candidates: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not item:
            continue
        found = shutil.which(item) or (item if Path(item).is_file() else "")
        if not found:
            continue
        resolved = str(Path(found).resolve())
        if resolved in seen:
            continue
        seen.add(resolved)
        candidates.append(found)
    return candidates


def probe_webkit_python(
    python: str, helper: Path | None = None, timeout: float = 5.0
) -> str | None:
    """Return WebKitGTK version when ``python`` can run the window helper."""
    script = helper or window_helper_path()
    if not script.is_file():
        return None
    try:
        result = subprocess.run(
            [python, str(script), "--check"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=system_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    detail = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
    return detail or "WebKitGTK tersedia"


def find_webkit_python(helper: Path | None = None) -> tuple[str, Path, str] | None:
    """Find a system Python that can open the WebKitGTK helper window."""
    script = helper or window_helper_path()
    if not script.is_file():
        return None
    for candidate in system_python_candidates():
        detail = probe_webkit_python(candidate, script)
        if detail:
            return candidate, script, detail
    return None


def _check_assets() -> Check:
    index = data_path("web", "dist", "index.html")
    regions = data_path("web", "dist", "regions.json")
    model = data_path("assets", "models", "coord_ctc_v1.onnx")
    maps = data_path("assets", "appsample_cache", "maps")
    missing = [
        label
        for label, path in (
            ("UI web/dist", index),
            ("regions.json", regions),
            ("model CTC", model),
            ("manifest chart", maps),
        )
        if not path.exists()
    ]
    if missing:
        return Check("Aset UI/data", "fail", "tidak ditemukan: " + ", ".join(missing))
    metas = sorted(maps.glob("*_meta.json"))
    if not metas:
        return Check("Aset UI/data", "fail", f"tidak ada *_meta.json di {maps}")
    return Check(
        "Aset UI/data",
        "ok",
        f"{len(metas)} manifest chart + model CTC + UI di {index.parent}",
    )


def _check_session() -> Check:
    if not sys.platform.startswith("linux"):
        return Check("Sesi grafis", "ok", f"{platform.system()} ({platform.release()})")
    wayland = bool(os.environ.get("WAYLAND_DISPLAY")) or (
        os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
    )
    x11 = bool(os.environ.get("DISPLAY"))
    if wayland:
        detail = f"Wayland (WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '-')})"
        if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            detail += " · Hyprland"
        return Check("Sesi grafis", "ok", detail)
    if x11:
        return Check("Sesi grafis", "ok", f"X11 (DISPLAY={os.environ.get('DISPLAY')})")
    return Check(
        "Sesi grafis",
        "warn",
        "tidak ada WAYLAND_DISPLAY/DISPLAY; jalankan dari sesi desktop untuk tracking",
    )


def _check_capture() -> Check:
    try:
        from .capture import available_backends, detect_backend_name
    except Exception as exc:  # noqa: BLE001 - broken install/import
        return Check("Capture", "fail", f"backend capture gagal dimuat: {exc}")
    name = detect_backend_name()
    available = available_backends()
    if available.get(name):
        detail = f"auto -> {name}"
        if name == "grim" and not shutil.which("hyprctl"):
            detail += " (hyprctl tidak ada; monitor dipilih grim)"
        if name == "portal":
            detail += " (opsional; pilih window game saat pertama start)"
        return Check("Capture", "ok", detail)
    if name == "grim":
        hint = package_hint("grim")
        return Check(
            "Capture",
            "fail",
            f"auto -> grim tidak tersedia (butuh Wayland wlroots/Hyprland). {hint}",
        )
    if name == "portal":
        hint = package_hint("portal")
        return Check("Capture", "fail", f"auto -> portal tidak tersedia. {hint}")
    return Check("Capture", "fail", f"auto -> {name} tidak tersedia (paket mss tidak ada?)")


def _check_window() -> Check:
    has_webview = importlib.util.find_spec("webview") is not None
    if sys.platform.startswith("win"):
        if has_webview:
            return Check("Jendela native", "ok", "pywebview + WebView2 (Edge Chromium)")
        return Check(
            "Jendela native",
            "warn",
            "pywebview belum terpasang; pakai --browser atau: pip install pywebview",
        )
    if not sys.platform.startswith("linux"):
        if has_webview:
            return Check("Jendela native", "ok", f"pywebview ({sys.platform})")
        return Check("Jendela native", "warn", "pywebview belum terpasang; pakai --browser")
    if has_webview and ensure_webkit_available():
        return Check("Jendela native", "ok", "pywebview + WebKitGTK/PyGObject")
    helper = find_webkit_python()
    if helper is not None:
        python, _script, detail = helper
        return Check(
            "Jendela native",
            "ok",
            f"helper WebKitGTK sistem ({python}, {detail})",
        )
    return Check(
        "Jendela native",
        "warn",
        "WebKitGTK/PyGObject tidak ditemukan; pakai --browser atau: "
        + package_hint("window"),
    )


def _check_hotkeys() -> Check:
    from . import hotkeys

    if sys.platform.startswith("win"):
        return Check(
            "Hotkey global",
            "ok",
            "Raw Input pasif (tanpa admin) · fallback RegisterHotKey",
        )
    if not sys.platform.startswith("linux"):
        return Check(
            "Hotkey global",
            "warn",
            "belum ada backend untuk OS ini; hotkey di dalam aplikasi tetap jalan",
        )
    devices = hotkeys.evdev_device_paths()
    fallbacks: list[str] = []
    if hotkeys._x11_session():
        fallbacks.append("XRecord/X11")
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        fallbacks.append("bind runtime Hyprland")
    wayland = bool(os.environ.get("WAYLAND_DISPLAY")) or (
        os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
    )
    if wayland:
        fallbacks.append("portal GlobalShortcuts")
    if devices:
        detail = f"evdev pasif ({len(devices)} device /dev/input terbaca, tanpa grab)"
        if fallbacks:
            detail += " · fallback: " + ", ".join(fallbacks)
        return Check("Hotkey global", "ok", detail)
    if fallbacks:
        return Check(
            "Hotkey global",
            "warn",
            "evdev tidak terbaca (grup input/udev/ACL); fallback: "
            + ", ".join(fallbacks),
        )
    return Check(
        "Hotkey global",
        "warn",
        "tidak ada backend global; hotkey di dalam aplikasi tetap jalan",
    )


def _check_detection() -> Check:
    """Report the active monitor/game-window detection backend honestly."""
    from . import overlay

    source = overlay.platform_monitor_source()
    if source == "none":
        wayland = bool(os.environ.get("WAYLAND_DISPLAY")) or (
            os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
        )
        if wayland:
            return Check(
                "Deteksi monitor",
                "warn",
                "Wayland non-Hyprland: overlay mengikuti posisi default compositor "
                "(bukan klaim kanan-atas monitor game); deteksi jendela game belum tersedia",
            )
        return Check(
            "Deteksi monitor",
            "warn",
            "tidak ada sesi X11/Hyprland/Windows; posisi overlay memakai default jendela",
        )
    monitors = overlay.platform_monitors()
    if not monitors:
        hint = " (pasang xrandr)" if source == "X11 XRandR" else ""
        return Check("Deteksi monitor", "warn", f"{source}: tidak ada monitor terdeteksi{hint}")
    if source == "Hyprland":
        detail = (
            f"Hyprland hyprctl · {len(monitors)} monitor · posisi/pin lewat hyprctl"
        )
    elif source == "Win32 EnumDisplayMonitors":
        detail = (
            f"Win32 EnumDisplayMonitors + EnumWindows · {len(monitors)} monitor · "
            "posisi/pin/click-through Win32"
        )
    else:
        detail = (
            f"X11 EWMH + XRandR · {len(monitors)} monitor · "
            "posisi lewat window.move + GTK keep-above"
        )
    return Check("Deteksi monitor", "ok", detail)


def _check_browser() -> Check:
    if sys.platform.startswith("win") or sys.platform == "darwin":
        return Check("Browser cadangan", "ok", f"browser sistem via webbrowser ({sys.platform})")
    opener = shutil.which("xdg-open")
    if opener:
        return Check("Browser cadangan", "ok", f"xdg-open tersedia ({opener})")
    return Check(
        "Browser cadangan",
        "warn",
        "xdg-open tidak ditemukan; mode --browser mungkin tetap jalan lewat webbrowser",
    )


def collect_checks() -> list[Check]:
    return [
        _check_assets(),
        _check_session(),
        _check_capture(),
        _check_hotkeys(),
        _check_detection(),
        _check_window(),
        _check_browser(),
    ]


def header_line() -> str:
    release = read_os_release()
    distro = release.get("PRETTY_NAME") or release.get("NAME") or platform.system()
    mode = "bundle" if is_frozen() else "source"
    return (
        f"Astral Atlas {__version__} ({mode}) · {distro} · "
        f"{platform.system()} {platform.machine()} · Python "
        f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    )


def render_report(checks: list[Check], *, header: str | None = None) -> str:
    labels = {"ok": "[ OK ]", "warn": "[WARN]", "fail": "[FAIL]"}
    lines = [header or header_line()]
    for check in checks:
        lines.append(f"{labels.get(check.status, '[????]')} {check.name:<16} {check.detail}")
    failures = [check for check in checks if check.status == "fail"]
    warnings = [check for check in checks if check.status == "warn"]
    if failures:
        lines.append("\nAda masalah yang perlu diperbaiki sebelum tracker dipakai.")
    elif warnings:
        lines.append("\nBisa dijalankan; perhatikan peringatan di atas.")
    else:
        lines.append("\nSemua pemeriksaan lolos.")
    return "\n".join(lines) + "\n"


def run_doctor(stream: TextIO | None = None) -> int:
    checks = collect_checks()
    report = render_report(checks)
    target = stream or sys.stdout
    target.write(report)
    target.flush()
    return 1 if any(check.status == "fail" for check in checks) else 0


__all__ = [
    "Check",
    "collect_checks",
    "distro_family",
    "ensure_webkit_available",
    "find_webkit_python",
    "header_line",
    "package_hint",
    "probe_webkit_python",
    "read_os_release",
    "render_report",
    "run_doctor",
    "system_python_candidates",
    "window_helper_path",
]
