#!/usr/bin/env python3
"""Install (or remove) the Astral Atlas desktop launcher on Linux.

The launcher is a normal ``.desktop`` entry plus a hicolor icon set, so the app
opens from the desktop environment's application menu, rofi, wofi, or any
``xdg-open``-aware launcher without a terminal. It points at the project's
virtualenv interpreter and ``scripts/run_desktop.py`` with absolute paths, so
it keeps working no matter which directory the launcher starts from.

Examples:
    python scripts/install_launcher.py              # install, build UI if needed
    python scripts/install_launcher.py --no-build   # refuse to run npm
    python scripts/install_launcher.py --uninstall  # remove entry + icons
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "packaging" / "astral-atlas.desktop.in"
ICON_DIR = ROOT / "packaging" / "icons"
DESKTOP_NAME = "astral-atlas.desktop"
ICON_NAME = "astral-atlas"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
VALIDATE_BINARY = "desktop-file-validate"


def data_home() -> Path:
    """XDG data directory (``~/.local/share`` unless overridden)."""
    raw = os.environ.get("XDG_DATA_HOME")
    return Path(raw).expanduser() if raw else Path.home() / ".local" / "share"


def default_apps_dir() -> Path:
    return data_home() / "applications"


def default_icons_dir() -> Path:
    return data_home() / "icons"


def default_python(root: Path = ROOT) -> Path:
    """The project interpreter, falling back to the running one."""
    candidates = (
        root / ".venv" / "bin" / "python",
        root / ".venv" / "Scripts" / "python.exe",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def exec_quote(value: str) -> str:
    """Quote one ``Exec=`` argument per the Desktop Entry specification.

    Inside double quotes the spec reserves ``"``, ``\\``, ``$`` and a backtick;
    everything else (including spaces) may stay as-is.
    """
    if "\n" in value or "\r" in value:
        raise ValueError("desktop entry values cannot contain newlines")
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
    )
    return f'"{escaped}"'


def desktop_exec(python: Path, script: Path) -> str:
    """Build the ``Exec=`` line for the project interpreter and script."""
    return f"{exec_quote(str(python))} {exec_quote(str(script))}"


def desktop_value(value: str) -> str:
    """Escape a plain desktop-entry string value (Path=, Icon=).

    These keys take raw string values, not shell-style quoted argv, so spaces
    stay unquoted; only the desktop-entry escapes and newlines are handled.
    """
    if "\n" in value or "\r" in value:
        raise ValueError("desktop entry values cannot contain newlines")
    return value.replace("\\", "\\\\").replace("\t", "\\t")


def render_entry(
    template: str,
    *,
    exec_line: str,
    workdir: Path,
    icon: str,
) -> str:
    """Fill the launcher template without touching the file system."""
    return (
        template.replace("@EXEC@", exec_line)
        .replace("@PATH@", desktop_value(str(workdir)))
        .replace("@ICON@", desktop_value(icon))
    )


def _run(command: list[str], *, cwd: Path | None = None) -> None:
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=str(cwd) if cwd else None, check=True)


def ensure_web_build(root: Path = ROOT, *, build: bool = True, install: bool = True) -> Path:
    """Make sure ``web/dist`` exists, optionally running the Vite build."""
    index = root / "web" / "dist" / "index.html"
    if index.is_file():
        return index
    if not build:
        raise SystemExit(
            f"UI belum dibangun di {index.parent}\n"
            "Jalankan: cd web && npm install && npm run build"
        )
    npm = shutil.which("npm")
    if not npm:
        raise SystemExit(
            "UI belum dibangun dan `npm` tidak ditemukan.\n"
            "Pasang Node.js, lalu jalankan: cd web && npm install && npm run build"
        )
    web = root / "web"
    if install and not (web / "node_modules").is_dir():
        _run([npm, "install"], cwd=web)
    _run([npm, "run", "build"], cwd=web)
    if not index.is_file():
        raise SystemExit(f"build selesai tetapi {index} masih tidak ada")
    return index


def validate_entry(text: str) -> None:
    """Run ``desktop-file-validate`` when the distro provides it."""
    binary = shutil.which(VALIDATE_BINARY)
    if not binary:
        return
    with tempfile.NamedTemporaryFile(
        "w", suffix=".desktop", prefix="astral-atlas-", delete=False
    ) as handle:
        handle.write(text)
        temporary = Path(handle.name)
    try:
        result = subprocess.run(
            [binary, str(temporary)], capture_output=True, text=True, check=False
        )
    finally:
        temporary.unlink(missing_ok=True)
    if result.returncode != 0:
        details = (result.stdout + result.stderr).strip()
        raise SystemExit(f"desktop-file-validate menolak launcher:\n{details}")


def install_icons(source_dir: Path = ICON_DIR, icons_dir: Path | None = None) -> list[Path]:
    """Copy the SVG and every pre-rendered PNG into the hicolor theme."""
    target_root = icons_dir or default_icons_dir()
    installed: list[Path] = []
    svg = source_dir / f"{ICON_NAME}.svg"
    if svg.is_file():
        target = target_root / "hicolor" / "scalable" / "apps" / f"{ICON_NAME}.svg"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(svg, target)
        installed.append(target)
    for size in ICON_SIZES:
        source = source_dir / f"{ICON_NAME}-{size}.png"
        if not source.is_file():
            continue
        target = (
            target_root
            / "hicolor"
            / f"{size}x{size}"
            / "apps"
            / f"{ICON_NAME}.png"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        installed.append(target)
    return installed


def icon_value(icons_dir: Path | None = None) -> str:
    """Use the theme name for the standard location, an absolute path otherwise."""
    target_root = icons_dir or default_icons_dir()
    standard = target_root.resolve() == default_icons_dir().resolve()
    if standard:
        return ICON_NAME
    return str(target_root / "hicolor" / "256x256" / "apps" / f"{ICON_NAME}.png")


def refresh_caches(apps_dir: Path, icons_dir: Path | None = None) -> None:
    """Best-effort menu/icon cache refresh; missing helpers are fine."""
    target_root = icons_dir or default_icons_dir()
    commands = []
    if shutil.which("update-desktop-database"):
        commands.append(["update-desktop-database", str(apps_dir)])
    if shutil.which("gtk-update-icon-cache"):
        commands.append(["gtk-update-icon-cache", "-f", "-t", str(target_root / "hicolor")])
    for command in commands:
        subprocess.run(
            command,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def install(
    *,
    root: Path = ROOT,
    python: Path | None = None,
    apps_dir: Path | None = None,
    icons_dir: Path | None = None,
    build: bool = True,
    install_node_modules: bool = True,
    dry_run: bool = False,
) -> list[Path]:
    """Install the launcher and return every written path."""
    script = root / "scripts" / "run_desktop.py"
    if not script.is_file():
        raise SystemExit(f"script desktop tidak ditemukan: {script}")
    template_path = root / "packaging" / "astral-atlas.desktop.in"
    if not template_path.is_file():
        raise SystemExit(f"template launcher tidak ditemukan: {template_path}")
    interpreter = (
        Path(python).expanduser().resolve() if python else default_python(root)
    )
    if not interpreter.is_file():
        raise SystemExit(f"Python interpreter tidak ditemukan: {interpreter}")

    ensure_web_build(root, build=build, install=install_node_modules)

    applications = apps_dir or default_apps_dir()
    icons = icons_dir or default_icons_dir()
    entry = render_entry(
        template_path.read_text(encoding="utf-8"),
        exec_line=desktop_exec(interpreter, script),
        workdir=root,
        icon=icon_value(icons),
    )
    validate_entry(entry)

    desktop_file = applications / DESKTOP_NAME
    if dry_run:
        print(entry, end="")
        return [desktop_file]

    applications.mkdir(parents=True, exist_ok=True)
    desktop_file.write_text(entry, encoding="utf-8")
    desktop_file.chmod(0o644)
    written = [desktop_file]
    written.extend(install_icons(root / "packaging" / "icons", icons))
    refresh_caches(applications, icons)
    return written


def uninstall(
    *,
    apps_dir: Path | None = None,
    icons_dir: Path | None = None,
    dry_run: bool = False,
) -> list[Path]:
    """Remove the launcher entry and its icon files."""
    applications = apps_dir or default_apps_dir()
    icons = icons_dir or default_icons_dir()
    candidates = [applications / DESKTOP_NAME]
    candidates.append(icons / "hicolor" / "scalable" / "apps" / f"{ICON_NAME}.svg")
    for size in ICON_SIZES:
        candidates.append(
            icons / "hicolor" / f"{size}x{size}" / "apps" / f"{ICON_NAME}.png"
        )
    removed: list[Path] = []
    for path in candidates:
        if not path.exists():
            continue
        if dry_run:
            print(f"would remove {path}")
            removed.append(path)
            continue
        path.unlink()
        removed.append(path)
    if not dry_run:
        refresh_caches(applications, icons)
    return removed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--uninstall", action="store_true", help="remove the launcher and icons"
    )
    parser.add_argument(
        "--no-build",
        action="store_true",
        help="do not run the Vite build when web/dist is missing",
    )
    parser.add_argument(
        "--no-install",
        action="store_true",
        help="do not run npm install when node_modules is missing",
    )
    parser.add_argument(
        "--python",
        type=Path,
        default=None,
        help="interpreter for the launcher (default: .venv/bin/python)",
    )
    parser.add_argument(
        "--applications-dir",
        type=Path,
        default=None,
        help="override the applications directory (default: XDG data home)",
    )
    parser.add_argument(
        "--icons-dir",
        type=Path,
        default=None,
        help="override the icon theme root (default: XDG data home/icons)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print what would be written/removed"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.uninstall:
        removed = uninstall(
            apps_dir=args.applications_dir,
            icons_dir=args.icons_dir,
            dry_run=args.dry_run,
        )
        if not removed:
            print("Launcher Astral Atlas tidak terpasang.")
        elif not args.dry_run:
            print(f"Dihapus: {len(removed)} file launcher/ikon.")
        return 0

    written = install(
        python=args.python,
        apps_dir=args.applications_dir,
        icons_dir=args.icons_dir,
        build=not args.no_build,
        install_node_modules=not args.no_install,
        dry_run=args.dry_run,
    )
    if args.dry_run:
        return 0
    print("\nLauncher terpasang:")
    for path in written:
        print(f"  {path}")
    print(
        "\nBuka lewat menu aplikasi / rofi dengan nama **Astral Atlas**.\n"
        f"Hapus dengan: {sys.executable} {Path(__file__).resolve()} --uninstall"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
