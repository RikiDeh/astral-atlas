#!/usr/bin/env python3
"""Build and smoke-test the onedir bundle (PyInstaller; Linux & Windows).

The bundle is written to ``dist/AstralAtlas/`` (git-ignored); the executable
is ``AstralAtlas`` on Linux and ``AstralAtlas.exe`` on Windows. It embeds the
built web UI, the 1 MB CTC model, the small chart manifests/masks and the
helper scripts; game maps, caches and RapidOCR are not shipped.

Examples:
    python scripts/build_bundle.py
    python scripts/build_bundle.py --no-web-build
    python scripts/build_bundle.py --skip-smoke
"""

from __future__ import annotations

import argparse
import hashlib
import json
import mmap
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.install_launcher import ensure_web_build  # noqa: E402

SPEC = ROOT / "packaging" / "astral-atlas.spec"
ENTRY = ROOT / "packaging" / "astral_atlas.py"
README_BUNDLE = ROOT / "packaging" / "README-BUNDLE.txt"
MODEL = ROOT / "assets" / "models" / "coord_ctc_v1.onnx"
MAPS = ROOT / "assets" / "appsample_cache" / "maps"
BUNDLE_NAME = "AstralAtlas"
INTERNAL = "_internal"


def bundle_readme_name(platform_name: str | None = None) -> str:
    """Packaging README template for ``platform_name`` (default: host)."""
    name = sys.platform if platform_name is None else platform_name
    return "README-WINDOWS.txt" if name.startswith("win") else "README-BUNDLE.txt"


def executable_name(platform_name: str | None = None) -> str:
    """Name of the bundle executable on ``platform_name`` (default: host)."""
    name = sys.platform if platform_name is None else platform_name
    return BUNDLE_NAME + (".exe" if name.startswith("win") else "")


def required_layout(platform_name: str | None = None) -> tuple[str, ...]:
    return (executable_name(platform_name), *REQUIRED_LAYOUT[1:])


REQUIRED_LAYOUT = (
    executable_name(),
    f"{INTERNAL}/web/dist/index.html",
    f"{INTERNAL}/web/dist/regions.json",
    f"{INTERNAL}/web/dist/markers/main.json",
    f"{INTERNAL}/web/dist/tiles/main/0/0/0.webp",
    f"{INTERNAL}/web/dist/icons/310000620.png",
    f"{INTERNAL}/assets/models/coord_ctc_v1.onnx",
    f"{INTERNAL}/assets/appsample_cache/maps/main_meta.json",
    f"{INTERNAL}/tracker/capture/portal_helper.py",
    f"{INTERNAL}/tracker/capture/portal_protocol.py",
    f"{INTERNAL}/tracker/window_helper.py",
    f"{INTERNAL}/webview/js/state.js",
    "README.txt",
)

#: Large first-party game map caches that must never ship in the bundle.
FORBIDDEN_LAYOUT = (
    f"{INTERNAL}/assets/maps",
    f"{INTERNAL}/assets/appsample_cache/charts",
    f"{INTERNAL}/assets/appsample_cache/tiles",
)


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


def dir_size(path: Path) -> int:
    # Do not follow symlinks: PyInstaller links many duplicated OpenCV libs.
    return sum(
        entry.lstat().st_size
        for entry in path.rglob("*")
        if entry.is_file() and not entry.is_symlink()
    )


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def check_preconditions(root: Path = ROOT) -> dict[str, Path]:
    """Validate build inputs and return the key paths."""
    try:
        import PyInstaller  # noqa: F401
    except ImportError as exc:
        raise SystemExit(
            "PyInstaller belum terpasang. Jalankan: pip install -e '.[bundle]'"
        ) from exc
    try:
        import webview  # noqa: F401
    except ImportError as exc:
        raise SystemExit(
            "pywebview belum terpasang. Jalankan: pip install -e '.[desktop,bundle]'"
        ) from exc

    paths = {
        "spec": root / "packaging" / "astral-atlas.spec",
        "entry": root / "packaging" / "astral_atlas.py",
        "model": root / "assets" / "models" / "coord_ctc_v1.onnx",
        "maps": root / "assets" / "appsample_cache" / "maps",
        "dist": root / "web" / "dist",
        "readme": root / "packaging" / bundle_readme_name(),
    }
    for name in ("spec", "entry", "model", "readme"):
        if not paths[name].is_file():
            raise SystemExit(f"File build tidak ditemukan: {paths[name]}")
    if not paths["maps"].is_dir() or not list(paths["maps"].glob("*_meta.json")):
        raise SystemExit(
            f"Manifest peta tidak ditemukan di {paths['maps']}\n"
            "Jalankan pipeline aset (lihat docs/SETUP.md)."
        )
    dist = paths["dist"]
    for name in ("index.html", "regions.json", "markers", "tiles", "icons"):
        if not (dist / name).exists():
            raise SystemExit(
                f"UI belum lengkap: {dist / name} tidak ada.\n"
                "Jalankan: cd web && npm run build, lalu pipeline aset di docs/SETUP.md"
            )
    return paths


def build_web(root: Path, *, build: bool, install: bool) -> None:
    ensure_web_build(root, build=build, install=install)


def run_pyinstaller(
    root: Path,
    *,
    dist_dir: Path,
    work_dir: Path,
    spec: Path,
    console: bool = False,
) -> Path:
    env = dict(os.environ)
    if console:
        env["ASTRAL_CONSOLE"] = "1"
    else:
        env.pop("ASTRAL_CONSOLE", None)
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--log-level",
        "WARN",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        str(spec),
    ]
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=str(root), env=env, check=True)
    bundle = dist_dir / BUNDLE_NAME
    exe = bundle / executable_name()
    if not exe.is_file():
        raise SystemExit(f"PyInstaller selesai tetapi executable tidak ada: {exe}")
    return bundle


def copy_runtime_assets(bundle: Path, root: Path) -> None:
    """Copy web/dist and the bundle README outside PyInstaller's traversal."""
    internal = bundle / INTERNAL
    target = internal / "web" / "dist"
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(root / "web" / "dist", target)
    readme = root / "packaging" / bundle_readme_name()
    if not readme.is_file():
        readme = root / "packaging" / "README-BUNDLE.txt"
    shutil.copy2(readme, bundle / "README.txt")


def verify_layout(bundle: Path) -> list[str]:
    """Check the files runtime path resolution needs; return problems."""
    missing = [
        str(bundle / relative)
        for relative in required_layout()
        if not (bundle / relative).exists()
    ]
    for relative in FORBIDDEN_LAYOUT:
        path = bundle / relative
        if path.exists():
            missing.append(f"unexpected large asset in bundle: {path}")
    return missing


def smoke_help(exe: Path) -> None:
    for args in (["--help"], ["--version"], ["--run-tracker", "--help"], ["--run-tracker", "--version"]):
        result = subprocess.run(
            [str(exe), *args],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if result.returncode != 0:
            raise SystemExit(
                f"smoke test gagal: {exe.name} {' '.join(args)} exit {result.returncode}\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
            )
    print("smoke: --help, --version, dan --run-tracker --help/--version OK", flush=True)


def smoke_tracker_offline(exe: Path, root: Path = ROOT) -> None:
    exe = exe.resolve()
    sample = root / "assets" / "sample_screen.png"
    if not sample.is_file():
        print("smoke: assets/sample_screen.png tidak ada; lewati OCR offline", flush=True)
        return
    # Run from a temp copy so the frozen tracker cannot read repo assets by accident.
    with tempfile.TemporaryDirectory(prefix="astral-atlas-ocr-") as temp:
        temp_path = Path(temp)
        local_sample = temp_path / "sample.png"
        shutil.copy2(sample, local_sample)
        result = subprocess.run(
            [
                str(exe),
                "--run-tracker",
                "--image",
                str(local_sample),
                "--once",
                "--no-server",
            ],
            cwd=str(temp_path),
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    output = result.stdout + result.stderr
    if result.returncode != 0 or "LOCKED" not in output or "region=mengzhou" not in output:
        raise SystemExit(
            "smoke test OCR offline gagal (bundle maps/model?)\n"
            f"exit {result.returncode}\n{output}"
        )
    print("smoke: tracker offline membaca sample_screen.png -> LOCKED mengzhou", flush=True)


def _http_get(url: str, timeout: float = 10.0) -> tuple[int, bytes]:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.status, response.read()


def smoke_headless(exe: Path, bundle: Path, timeout: float = 45.0) -> None:
    """Copy the bundle outside the repo, serve its UI, and fetch real assets."""
    with tempfile.TemporaryDirectory(prefix="astral-atlas-smoke-") as temp:
        temp_path = Path(temp)
        copied = temp_path / BUNDLE_NAME
        shutil.copytree(bundle, copied, symlinks=True)
        port = free_port()
        process = subprocess.Popen(
            [str(copied / executable_name()), "--headless", "--port", str(port)],
            cwd=str(temp_path),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            deadline = time.monotonic() + timeout
            ready = False
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    out, err = process.communicate(timeout=2)
                    raise SystemExit(
                        f"smoke headless keluar lebih awal ({process.returncode})\n"
                        f"stdout:\n{out}\nstderr:\n{err}"
                    )
                try:
                    status, body = _http_get(base + "/", timeout=2.0)
                    if status == 200 and b"<div id=\"root\"" in body:
                        ready = True
                        break
                except OSError:
                    time.sleep(0.2)
            if not ready:
                raise SystemExit("smoke headless: UI tidak merespons")

            status, raw = _http_get(base + "/regions.json")
            regions = json.loads(raw).get("regions", [])
            if status != 200 or len(regions) < 15:
                raise SystemExit(f"smoke: regions.json tidak lengkap ({len(regions)})")
            status, raw = _http_get(base + "/markers/main.json")
            if status != 200 or not json.loads(raw):
                raise SystemExit("smoke: markers/main.json kosong")
            status, raw = _http_get(base + "/tiles/main/0/0/0.webp")
            if status != 200 or raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
                raise SystemExit("smoke: tile WebP tidak valid")
            status, raw = _http_get(base + "/icons/310000620.png")
            if status != 200 or raw[:8] != b"\x89PNG\r\n\x1a\n":
                raise SystemExit("smoke: ikon marker tidak valid")
            status, raw = _http_get(base + "/app-config.json")
            if status != 200 or json.loads(raw).get("trackerPort") != 8765:
                raise SystemExit("smoke: app-config.json salah")
            print(
                "smoke: bundle dari folder sementara menyajikan UI, 15 region, marker, tile WebP, ikon",
                flush=True,
            )
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def bundle_report(bundle: Path) -> None:
    total = dir_size(bundle)
    print("\nBundle selesai:")
    print(f"  path : {bundle}")
    print(f"  size : {human_size(total)} ({total} bytes)")
    internal = bundle / INTERNAL
    for name in ("web/dist", "assets", "tracker", "torch", "numpy", "cv2", "onnxruntime"):
        path = internal / name
        if path.exists():
            print(f"  {name:14s}: {human_size(dir_size(path) if path.is_dir() else path.stat().st_size)}")
    print(f"  exe  : {bundle / executable_name()}")


def windows_archive_basename(version: str, arch: str = "x86_64") -> str:
    return f"astral-atlas-{version}-windows-{arch}"


def package_windows_zip(
    bundle: Path, output_dir: Path, version: str, arch: str = "x86_64"
) -> tuple[Path, Path]:
    """Zip a Windows onedir bundle with a SHA-256 checksum next to it."""
    base = windows_archive_basename(version, arch)
    output_dir.mkdir(parents=True, exist_ok=True)
    archive = Path(
        shutil.make_archive(
            str(output_dir / base),
            "zip",
            root_dir=bundle.parent,
            base_dir=bundle.name,
        )
    )
    digest = hashlib.sha256()
    with archive.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    checksum = output_dir / f"{archive.name}.sha256"
    checksum.write_text(f"{digest.hexdigest()}  {archive.name}\n", encoding="utf-8")
    return archive, checksum


_GLIBC_SYMBOL = re.compile(rb"GLIBC_(\d+)\.(\d+)")


def min_glibc_version(bundle: Path) -> str | None:
    """Highest ``GLIBC_x.y`` symbol version referenced by ELF files in a bundle.

    This is what the release archive really requires, independent of which
    builder image or host produced it. Returns None when no ELF binaries are
    present (e.g. a Windows bundle or fake test bundle).
    """
    best = (0, 0)
    for entry in bundle.rglob("*"):
        if not entry.is_file() or entry.is_symlink():
            continue
        try:
            with entry.open("rb") as handle:
                if handle.read(4) != b"\x7fELF":
                    continue
            if entry.stat().st_size == 0:
                continue
            with entry.open("rb") as handle, mmap.mmap(
                handle.fileno(), 0, access=mmap.ACCESS_READ
            ) as mapped:
                for match in _GLIBC_SYMBOL.finditer(mapped):
                    version = (int(match.group(1)), int(match.group(2)))
                    if version > best:
                        best = version
        except (OSError, ValueError):
            continue
    if best == (0, 0):
        return None
    return f"{best[0]}.{best[1]}"


def write_build_info(bundle: Path, *, container: bool | None = None) -> dict:
    """Record what really built this bundle (platform, Python, glibc)."""
    if container is None:
        container = os.environ.get("ASTRAL_CONTAINER_BUILD") == "1"
    info = {
        "platform": sys.platform,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "glibc": min_glibc_version(bundle),
        "container": bool(container),
    }
    target = bundle / INTERNAL / "build-info.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    return info


def read_build_info(bundle: Path) -> dict:
    """Read ``_internal/build-info.json`` if present ({} otherwise)."""
    try:
        data = json.loads((bundle / INTERNAL / "build-info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "dist",
        help="PyInstaller dist directory (default: dist/)",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=ROOT / "build" / "bundle",
        help="PyInstaller work directory (default: build/bundle/)",
    )
    parser.add_argument(
        "--no-web-build",
        action="store_true",
        help="do not run npm build even if web/dist is missing",
    )
    parser.add_argument(
        "--no-npm-install",
        action="store_true",
        help="do not run npm install when node_modules is missing",
    )
    parser.add_argument(
        "--skip-smoke",
        action="store_true",
        help="skip running the built executable",
    )
    parser.add_argument(
        "--console",
        action="store_true",
        help="build with a console window (debugging on Windows/terminal)",
    )
    parser.add_argument(
        "--windows-zip",
        action="store_true",
        help="after building, package a .zip + .sha256 for Windows releases",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.windows_zip and not sys.platform.startswith("win"):
        raise SystemExit(
            "--windows-zip hanya untuk build bundle di Windows (bukan cross-build dari "
            f"{sys.platform}); jalankan di Windows atau pakai CI Windows."
        )
    paths = check_preconditions()
    build_web(ROOT, build=not args.no_web_build, install=not args.no_npm_install)
    dist_dir = args.output_dir.resolve()
    work_dir = args.work_dir.resolve()
    dist_dir.mkdir(parents=True, exist_ok=True)
    bundle = run_pyinstaller(
        ROOT,
        dist_dir=dist_dir,
        work_dir=work_dir,
        spec=paths["spec"],
        console=args.console,
    )
    copy_runtime_assets(bundle, ROOT)
    write_build_info(bundle)
    missing = verify_layout(bundle)
    if missing:
        raise SystemExit("Bundle tidak lengkap:\n  " + "\n  ".join(missing))
    bundle_report(bundle)
    if not args.skip_smoke:
        exe = bundle / executable_name()
        smoke_help(exe)
        smoke_tracker_offline(exe, ROOT)
        smoke_headless(exe, bundle)
    if args.windows_zip:
        from tracker import __version__

        archive, checksum = package_windows_zip(bundle, dist_dir, __version__)
        print(f"windows zip : {archive} ({human_size(archive.stat().st_size)})")
        print(f"checksum    : {checksum}")
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
