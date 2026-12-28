#!/usr/bin/env python3
"""Build a distributable Linux release archive for Astral Atlas.

By default this builds the portable onedir bundle inside Debian 12 (glibc
2.36, Python 3.11) through Podman/Docker, then wraps it with ``install.sh``,
the application icons, README and version into::

    dist/astral-atlas-<version>-linux-<arch>.tar.gz
    dist/astral-atlas-<version>-linux-<arch>.tar.gz.sha256

Examples:
    python scripts/build_release.py                  # portable container build
    python scripts/build_release.py --no-build-bundle
    python scripts/build_release.py --skip-smoke     # faster local iteration
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import build_bundle  # noqa: E402
from scripts.install_launcher import ICON_NAME, ICON_SIZES  # noqa: E402
from tracker import __version__  # noqa: E402

BUNDLE_NAME = build_bundle.BUNDLE_NAME
CONTAINERFILE = ROOT / "packaging" / "Containerfile.bundle"
CONTAINER_IMAGE = "astral-atlas-bundle-builder:debian12"
INSTALL_SCRIPT = ROOT / "packaging" / "install.sh"
ICONS_DIR = ROOT / "packaging" / "icons"
RELEASE_README = ROOT / "packaging" / "README-RELEASE.txt"

ARCH_ALIASES = {
    "x86_64": "x86_64",
    "amd64": "x86_64",
    "aarch64": "aarch64",
    "arm64": "aarch64",
}


def human_size(size: int) -> str:
    return build_bundle.human_size(size)


def normalize_arch(machine: str | None = None) -> str:
    raw = (machine or platform.machine()).lower()
    return ARCH_ALIASES.get(raw, raw)


def release_basename(version: str, arch: str) -> str:
    return f"astral-atlas-{version}-linux-{arch}"


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def stage_icons(source_dir: Path, target_root: Path) -> None:
    """Lay the flat packaging/icons set out as a hicolor theme tree."""
    svg = source_dir / f"{ICON_NAME}.svg"
    if svg.is_file():
        target = target_root / "hicolor" / "scalable" / "apps" / f"{ICON_NAME}.svg"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(svg, target)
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


def build_environment_note(bundle: Path, min_glibc: str | None, arch: str) -> str:
    """Honest one-line description of how the archive was really built."""
    info = build_bundle.read_build_info(bundle)
    python_version = info.get("python") if isinstance(info.get("python"), str) else ""
    container = bool(info.get("container"))
    glibc = min_glibc or (info.get("glibc") if isinstance(info.get("glibc"), str) else None)
    if container and glibc == "2.36":
        py = python_version or "3.11"
        return f"Built inside Debian 12 (glibc 2.36, CPython {py}) for {arch}."
    if glibc:
        py = f", CPython {python_version}" if python_version else ""
        return (
            f"Built for {arch}{py} against glibc {glibc} (host build); this archive "
            f"requires glibc >= {glibc} (see MIN_GLIBC)."
        )
    py = f", CPython {python_version}" if python_version else ""
    return f"Built for {arch}{py}."


def stage_release(
    stage: Path,
    *,
    bundle: Path,
    version: str,
    root: Path = ROOT,
    arch: str = "x86_64",
) -> None:
    """Populate the top-level release directory."""
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    shutil.copytree(bundle, stage / BUNDLE_NAME, symlinks=True)
    install_script = root / "packaging" / "install.sh"
    if not install_script.is_file():
        install_script = INSTALL_SCRIPT
    shutil.copy2(install_script, stage / "install.sh")
    (stage / "install.sh").chmod(0o755)
    min_glibc = build_bundle.min_glibc_version(stage / BUNDLE_NAME)
    if min_glibc:
        (stage / "MIN_GLIBC").write_text(f"{min_glibc}\n", encoding="utf-8")
    readme = root / "packaging" / "README-RELEASE.txt"
    if not readme.is_file():
        readme = RELEASE_README
    note = build_environment_note(bundle, min_glibc, arch)
    readme_text = readme.read_text(encoding="utf-8")
    if "{{BUILD_INFO}}" in readme_text:
        readme_text = readme_text.replace("{{BUILD_INFO}}", note)
    else:
        readme_text = readme_text.rstrip("\n") + "\n" + note + "\n"
    (stage / "README.txt").write_text(readme_text, encoding="utf-8")
    (stage / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    license_file = root / "LICENSE"
    if license_file.is_file():
        shutil.copy2(license_file, stage / "LICENSE")
    assets_doc = root / "docs" / "ASSETS.md"
    if assets_doc.is_file():
        shutil.copy2(assets_doc, stage / "ASSETS.md")
    notices = root / "THIRD_PARTY_NOTICES.md"
    if notices.is_file():
        shutil.copy2(notices, stage / "THIRD_PARTY_NOTICES.md")
    icons_source = root / "packaging" / "icons"
    if not icons_source.is_dir():
        icons_source = ICONS_DIR
    stage_icons(icons_source, stage / "icons")


def release_layout_problems(stage: Path) -> list[str]:
    required = (
        "install.sh",
        "README.txt",
        "VERSION",
        "LICENSE",
        f"{BUNDLE_NAME}/{BUNDLE_NAME}",
        f"{BUNDLE_NAME}/_internal/web/dist/index.html",
        f"{BUNDLE_NAME}/_internal/web/dist/regions.json",
        f"{BUNDLE_NAME}/_internal/web/dist/markers/main.json",
        f"{BUNDLE_NAME}/_internal/assets/models/coord_ctc_v1.onnx",
        f"{BUNDLE_NAME}/_internal/assets/appsample_cache/maps/main_meta.json",
        f"{BUNDLE_NAME}/_internal/tracker/window_helper.py",
        "icons/hicolor/256x256/apps/astral-atlas.png",
        "icons/hicolor/scalable/apps/astral-atlas.svg",
    )
    problems = [f"missing: {relative}" for relative in required if not (stage / relative).is_file()]
    executable = stage / "install.sh"
    if executable.is_file() and not executable.stat().st_mode & 0o111:
        problems.append("install.sh is not executable")
    return problems


def find_container_runtime() -> str:
    override = os.environ.get("WUWA_CONTAINER_RUNTIME")
    for candidate in ([override] if override else []) + ["podman", "docker"]:
        if not candidate:
            continue
        found = shutil.which(candidate)
        if found:
            return found
    raise SystemExit(
        "Podman/Docker tidak ditemukan untuk build portabel.\n"
        "Pasang podman atau jalankan dengan --no-build-bundle memakai bundle lokal."
    )


def build_bundle_locally(root: Path = ROOT, *, skip_smoke: bool = False) -> Path:
    command = [
        sys.executable,
        str(root / "scripts" / "build_bundle.py"),
        "--no-web-build",
    ]
    if skip_smoke:
        command.append("--skip-smoke")
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=str(root), check=True)
    return root / "dist" / BUNDLE_NAME


def container_build_script(*, skip_smoke: bool) -> str:
    smoke = " --skip-smoke" if skip_smoke else ""
    return (
        "set -eu; "
        "python3 -m venv /tmp/venv; "
        "/tmp/venv/bin/pip install -e '.[desktop,bundle]'; "
        "ASTRAL_CONTAINER_BUILD=1 "
        f"/tmp/venv/bin/python scripts/build_bundle.py --no-web-build{smoke}"
    )


def build_bundle_in_container(
    root: Path = ROOT,
    *,
    runtime: str | None = None,
    skip_smoke: bool = False,
) -> Path:
    """Build the bundle in Debian 12 so it needs only glibc >= 2.36 (recorded in build-info)."""
    try:
        exe = runtime or find_container_runtime()
    except SystemExit as exc:
        raise ContainerUnavailable(str(exc)) from exc
    containerfile = root / "packaging" / "Containerfile.bundle"
    if not containerfile.is_file():
        raise ContainerUnavailable(f"Containerfile tidak ditemukan: {containerfile}")
    build_command = [
        exe,
        "build",
        "-t",
        CONTAINER_IMAGE,
        "-f",
        str(containerfile),
        str(containerfile.parent),
    ]
    print("+ " + " ".join(build_command), flush=True)
    try:
        subprocess.run(build_command, check=True)
        run_command = [
            exe,
            "run",
            "--rm",
            "-v",
            f"{root}:/src:z",
            "-w",
            "/src",
            CONTAINER_IMAGE,
            "sh",
            "-lc",
            container_build_script(skip_smoke=skip_smoke),
        ]
        print("+ " + " ".join(run_command), flush=True)
        subprocess.run(run_command, check=True)
    except subprocess.CalledProcessError as exc:
        raise ContainerUnavailable(f"build container gagal (exit {exc.returncode})") from exc
    return root / "dist" / BUNDLE_NAME


class ContainerUnavailable(RuntimeError):
    """The portable container build cannot run on this machine."""


def create_archive(
    stage_parent: Path,
    basename: str,
    output_dir: Path,
) -> tuple[Path, Path, str]:
    tar = shutil.which("tar")
    if not tar:
        raise SystemExit("perintah tar tidak ditemukan")
    output_dir.mkdir(parents=True, exist_ok=True)
    archive = output_dir / f"{basename}.tar.gz"
    temporary = output_dir / f".{basename}.tar.gz.tmp"
    command = [tar, "-C", str(stage_parent), "-czf", str(temporary), basename]
    print("+ " + " ".join(command), flush=True)
    try:
        subprocess.run(command, check=True)
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    digest = sha256_file(archive)
    checksum = output_dir / f"{basename}.tar.gz.sha256"
    checksum.write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    return archive, checksum, digest


def build_release(
    *,
    version: str | None = None,
    arch: str | None = None,
    output_dir: Path | None = None,
    bundle_dir: Path | None = None,
    no_build_bundle: bool = False,
    use_container: bool = True,
    skip_smoke: bool = False,
    verify_bundle: bool = True,
    verify_stage: bool = True,
    root: Path = ROOT,
    work_root: Path | None = None,
) -> tuple[Path, Path, str]:
    version = version or __version__
    arch = normalize_arch(arch)
    basename = release_basename(version, arch)
    output = (output_dir or root / "dist").resolve()

    if not no_build_bundle:
        if use_container:
            bundle = build_bundle_in_container(root, skip_smoke=skip_smoke)
        else:
            bundle = build_bundle_locally(root, skip_smoke=skip_smoke)
    else:
        bundle = (bundle_dir or root / "dist" / BUNDLE_NAME).resolve()

    if not (bundle / BUNDLE_NAME).is_file():
        raise SystemExit(f"bundle tidak ditemukan: {bundle / BUNDLE_NAME}")
    if verify_bundle:
        bundle_problems = build_bundle.verify_layout(bundle)
        if bundle_problems:
            raise SystemExit(
                "Bundle tidak lengkap:\n  " + "\n  ".join(bundle_problems)
            )

    work = (work_root or root / "build" / "release").resolve()
    work.mkdir(parents=True, exist_ok=True)
    stage_parent = Path(tempfile.mkdtemp(prefix="stage-", dir=work))
    try:
        stage = stage_parent / basename
        stage_release(stage, bundle=bundle, version=version, root=root, arch=arch)
        if verify_stage:
            problems = release_layout_problems(stage)
            if problems:
                raise SystemExit("Struktur rilis tidak lengkap:\n  " + "\n  ".join(problems))
        archive, checksum, digest = create_archive(stage_parent, basename, output)
    finally:
        shutil.rmtree(stage_parent, ignore_errors=True)

    min_glibc = build_bundle.min_glibc_version(bundle)
    print("\nRilis Linux siap:")
    print(f"  arsip   : {archive}")
    print(f"  ukuran  : {human_size(archive.stat().st_size)}")
    print(f"  sha256  : {digest}")
    print(f"  checksum: {checksum}")
    if min_glibc:
        print(f"  glibc   : >= {min_glibc} (lihat MIN_GLIBC di dalam arsip)")
    print("\nPasang di mesin target:")
    print(f"  tar -xzf {archive.name}")
    print(f"  cd {basename} && ./install.sh")
    return archive, checksum, digest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--container",
        action="store_true",
        help="build bundle portabel di Debian 12 via Podman/Docker (default)",
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="build bundle dengan Python host (hanya cocok untuk host glibc baru)",
    )
    parser.add_argument(
        "--no-build-bundle",
        action="store_true",
        help="pakai bundle yang sudah ada di dist/AstralAtlas",
    )
    parser.add_argument(
        "--bundle-dir",
        type=Path,
        default=None,
        help="folder bundle untuk --no-build-bundle (default: dist/AstralAtlas)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="folder arsip rilis (default: dist/)",
    )
    parser.add_argument("--version", default=None, help="versi rilis (default: tracker.__version__)")
    parser.add_argument("--arch", default=None, help="arsitektur target (default: host)")
    parser.add_argument(
        "--skip-smoke",
        action="store_true",
        help="lewati smoke test bundle saat build",
    )
    parser.add_argument(
        "--host-fallback",
        action="store_true",
        help=(
            "bila container tidak tersedia, build bundle di host (arsip jadi "
            "hanya cocok untuk glibc host atau lebih lama)"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.container and args.local:
        raise SystemExit("pilih salah satu: --container atau --local")
    if args.bundle_dir is not None and not args.no_build_bundle:
        raise SystemExit("--bundle-dir hanya dipakai bersama --no-build-bundle")
    use_container = not args.local
    try:
        build_release(
            version=args.version,
            arch=args.arch,
            output_dir=args.output_dir,
            bundle_dir=args.bundle_dir,
            no_build_bundle=args.no_build_bundle,
            use_container=use_container,
            skip_smoke=args.skip_smoke,
        )
    except ContainerUnavailable as exc:
        if not args.host_fallback:
            raise SystemExit(
                f"{exc}\n"
                "Pasang podman/docker, atau jalankan ulang dengan --host-fallback "
                "(arsip mengikuti glibc host)."
            ) from exc
        print(f"peringatan: {exc}; build di host", file=sys.stderr, flush=True)
        build_release(
            version=args.version,
            arch=args.arch,
            output_dir=args.output_dir,
            bundle_dir=args.bundle_dir,
            no_build_bundle=args.no_build_bundle,
            use_container=False,
            skip_smoke=args.skip_smoke,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
