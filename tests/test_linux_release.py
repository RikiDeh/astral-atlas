"""End-to-end tests for the Linux release installer and archive builder."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from scripts import build_bundle, build_release
from scripts.install_launcher import ICON_SIZES
from tracker import __version__

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Linux release tests run bash install.sh and POSIX paths",
)


def _fake_bundle(target: Path) -> Path:
    """A tiny complete bundle satisfying build_bundle.verify_layout."""
    bundle = target / "AstralAtlas"
    bundle.mkdir(parents=True)
    for relative in build_bundle.REQUIRED_LAYOUT:
        path = bundle / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if relative == build_bundle.BUNDLE_NAME:
            path.write_text('#!/bin/sh\necho "fake app $*"\n', encoding="utf-8")
            path.chmod(0o755)
        else:
            path.write_text(f"{relative}\n", encoding="utf-8")
    return bundle


def _fake_release_tree(tmp_path: Path) -> Path:
    """Stage the real installer + icons around a tiny executable bundle."""
    source = tmp_path / "src"
    bundle = source / "AstralAtlas"
    bundle.mkdir(parents=True)
    exe = bundle / "AstralAtlas"
    exe.write_text('#!/bin/sh\necho "fake app $*"\n', encoding="utf-8")
    exe.chmod(0o755)
    (bundle / "_internal").mkdir()
    shutil.copy2(ROOT / "packaging" / "install.sh", source / "install.sh")
    (source / "install.sh").chmod(0o755)
    shutil.copy2(ROOT / "packaging" / "README-RELEASE.txt", source / "README.txt")
    (source / "VERSION").write_text("9.9.9\n", encoding="utf-8")
    build_release.stage_icons(ROOT / "packaging" / "icons", source / "icons")
    return source


def _run_installer(
    source: Path,
    *args: str,
    home: Path,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["HOME"] = str(home)
    env.pop("XDG_DATA_HOME", None)
    for key in (
        "ASTRAL_ATLAS_PREFIX",
        "ASTRAL_ATLAS_BIN_DIR",
        "ASTRAL_ATLAS_APPS_DIR",
        "ASTRAL_ATLAS_ICONS_DIR",
    ):
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["bash", str(source / "install.sh"), *args],
        cwd=str(source),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_install_default_layout_wrapper_desktop_and_icons(tmp_path) -> None:
    source = _fake_release_tree(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    result = _run_installer(source, home=home)
    assert result.returncode == 0, result.stdout + result.stderr

    prefix = home / ".local" / "opt" / "astral-atlas"
    assert (prefix / "AstralAtlas").is_file()
    assert os.access(prefix / "AstralAtlas", os.X_OK)
    assert (prefix / "VERSION").read_text(encoding="utf-8").strip() == "9.9.9"
    assert (prefix / ".astral-atlas-install").is_file()
    assert (prefix / "install.sh").is_file()

    wrapper = home / ".local" / "bin" / "astral-atlas"
    assert wrapper.is_file() and os.access(wrapper, os.X_OK)
    env = {**os.environ, "HOME": str(home)}
    run = subprocess.run(
        [str(wrapper), "--doctor"], env=env, capture_output=True, text=True, check=False
    )
    assert run.returncode == 0
    assert "fake app --doctor" in run.stdout

    desktop = home / ".local" / "share" / "applications" / "astral-atlas.desktop"
    text = desktop.read_text(encoding="utf-8")
    assert f'Exec="{prefix / "AstralAtlas"}"' in text
    assert f"Path={home}" in text
    assert "Icon=astral-atlas" in text
    assert "StartupWMClass=AstralAtlas" in text
    assert "Terminal=false" in text
    assert "Actions=overlay;" in text
    assert "[Desktop Action overlay]" in text
    assert f'Exec="{prefix / "AstralAtlas"}" --overlay' in text
    validate = shutil.which("desktop-file-validate")
    if validate:
        checked = subprocess.run(
            [validate, str(desktop)], capture_output=True, text=True, check=False
        )
        assert checked.returncode == 0, checked.stdout + checked.stderr

    icons = home / ".local" / "share" / "icons" / "hicolor"
    assert (icons / "scalable" / "apps" / "astral-atlas.svg").is_file()
    for size in ICON_SIZES:
        assert (icons / f"{size}x{size}" / "apps" / "astral-atlas.png").is_file()


def test_install_custom_paths_with_spaces_and_custom_icon(tmp_path) -> None:
    source = _fake_release_tree(tmp_path)
    home = tmp_path / "home with space"
    home.mkdir()
    prefix = tmp_path / "My Apps" / "Astral Atlas"
    bin_dir = tmp_path / "bin dir"
    apps = tmp_path / "apps dir"
    icons = tmp_path / "icons dir"
    result = _run_installer(
        source,
        "--prefix",
        str(prefix),
        "--bin-dir",
        str(bin_dir),
        "--applications-dir",
        str(apps),
        "--icons-dir",
        str(icons),
        home=home,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    text = (apps / "astral-atlas.desktop").read_text(encoding="utf-8")
    assert f'Exec="{prefix / "AstralAtlas"}"' in text
    assert f"Icon={icons / 'hicolor' / '256x256' / 'apps' / 'astral-atlas.png'}" in text
    run = subprocess.run(
        [str(bin_dir / "astral-atlas"), "x y"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0 and "fake app x y" in run.stdout
    validate = shutil.which("desktop-file-validate")
    if validate:
        checked = subprocess.run(
            [validate, str(apps / "astral-atlas.desktop")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert checked.returncode == 0, checked.stdout + checked.stderr


def test_upgrade_preserves_user_data_and_uninstall_keeps_then_purges(tmp_path) -> None:
    source = _fake_release_tree(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    assert _run_installer(source, home=home).returncode == 0

    data_file = home / ".local" / "share" / "astral-atlas" / "localstorage" / "state"
    data_file.parent.mkdir(parents=True)
    data_file.write_text("found-markers", encoding="utf-8")

    upgraded = _run_installer(source, home=home)
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert data_file.read_text(encoding="utf-8") == "found-markers"

    prefix = home / ".local" / "opt" / "astral-atlas"
    uninstall = subprocess.run(
        ["bash", str(prefix / "install.sh"), "--uninstall"],
        env={**os.environ, "HOME": str(home)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert uninstall.returncode == 0, uninstall.stdout + uninstall.stderr
    assert not prefix.exists()
    assert not (home / ".local" / "bin" / "astral-atlas").exists()
    assert not (home / ".local" / "share" / "applications" / "astral-atlas.desktop").exists()
    assert not (home / ".local" / "share" / "icons" / "hicolor" / "256x256" / "apps" / "astral-atlas.png").exists()
    assert data_file.exists()
    assert "dipertahankan" in uninstall.stdout

    assert _run_installer(source, home=home).returncode == 0
    purge = _run_installer(source, "--uninstall", "--purge", home=home)
    assert purge.returncode == 0, purge.stdout + purge.stderr
    assert not (home / ".local" / "share" / "astral-atlas").exists()


def test_dry_run_writes_nothing_and_no_desktop_option_skips_launcher(tmp_path) -> None:
    source = _fake_release_tree(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    dry = _run_installer(source, "--dry-run", home=home)
    assert dry.returncode == 0
    assert "dry-run" in dry.stdout
    assert not (home / ".local" / "opt").exists()
    assert not (home / ".local" / "share").exists()

    minimal = _run_installer(source, "--no-desktop", "--no-bin", home=home)
    assert minimal.returncode == 0, minimal.stdout + minimal.stderr
    assert (home / ".local" / "opt" / "astral-atlas" / "AstralAtlas").is_file()
    assert not (home / ".local" / "bin" / "astral-atlas").exists()
    assert not (home / ".local" / "share" / "applications" / "astral-atlas.desktop").exists()
    assert not (home / ".local" / "share" / "icons" / "hicolor").exists()


def test_install_refuses_to_overwrite_foreign_prefix(tmp_path) -> None:
    source = _fake_release_tree(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    prefix = tmp_path / "foreign"
    prefix.mkdir()
    (prefix / "keep.txt").write_text("do not delete", encoding="utf-8")
    result = _run_installer(source, "--prefix", str(prefix), home=home)
    assert result.returncode != 0
    assert "bukan instalasi Astral Atlas" in result.stderr
    assert (prefix / "keep.txt").is_file()


def test_build_release_archive_contents_and_checksum(tmp_path) -> None:
    bundle = _fake_bundle(tmp_path)
    assert build_bundle.verify_layout(bundle) == []
    output = tmp_path / "out"
    archive, checksum, digest = build_release.build_release(
        version="9.9.9",
        arch="x86_64",
        output_dir=output,
        bundle_dir=bundle,
        no_build_bundle=True,
        work_root=tmp_path / "work",
        root=ROOT,
    )
    assert archive.name == "astral-atlas-9.9.9-linux-x86_64.tar.gz"
    assert archive.is_file() and archive.stat().st_size > 0
    expected = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert digest == expected
    assert checksum.name == archive.name + ".sha256"
    assert checksum.read_text(encoding="utf-8") == f"{expected}  {archive.name}\n"

    top = "astral-atlas-9.9.9-linux-x86_64"
    with tarfile.open(archive, "r:gz") as tar:
        names = set(tar.getnames())
        assert f"{top}/install.sh" in names
        assert f"{top}/README.txt" in names
        assert f"{top}/VERSION" in names
        assert f"{top}/LICENSE" in names
        assert f"{top}/ASSETS.md" in names
        assert f"{top}/THIRD_PARTY_NOTICES.md" in names
        assert f"{top}/AstralAtlas/AstralAtlas" in names
        assert f"{top}/icons/hicolor/256x256/apps/astral-atlas.png" in names
        install = tar.getmember(f"{top}/install.sh")
        assert install.mode & 0o111
        version = tar.extractfile(f"{top}/VERSION")
        assert version is not None and version.read().decode().strip() == "9.9.9"
        exe = tar.getmember(f"{top}/AstralAtlas/AstralAtlas")
        assert exe.mode & 0o111

    # The temporary staging directory is cleaned up.
    assert list((tmp_path / "work").glob("stage-*")) == []


def test_stage_release_records_min_glibc_and_host_build_note(tmp_path) -> None:
    bundle = _fake_bundle(tmp_path)
    elf = bundle / "_internal" / "libfake.so"
    elf.parent.mkdir(parents=True, exist_ok=True)
    elf.write_bytes(b"\x7fELF\x02\x01\x01" + b"\x00" * 32 + b"GLIBC_2.17\x00GLIBC_2.39\x00")
    stage = tmp_path / "stage"
    build_release.stage_release(
        stage, bundle=bundle, version="9.9.9", root=ROOT, arch="x86_64"
    )
    assert (stage / "MIN_GLIBC").read_text(encoding="utf-8") == "2.39\n"
    readme = (stage / "README.txt").read_text(encoding="utf-8")
    assert "{{BUILD_INFO}}" not in readme
    assert "requires glibc >= 2.39" in readme
    assert "host build" in readme
    assert not (stage / "MIN_GLIBC").is_dir()


def test_stage_release_reports_container_debian_build(tmp_path) -> None:
    bundle = _fake_bundle(tmp_path)
    info = {
        "platform": "linux",
        "python": "3.11",
        "glibc": "2.36",
        "container": True,
    }
    (bundle / "_internal" / "build-info.json").write_text(
        json.dumps(info), encoding="utf-8"
    )
    stage = tmp_path / "stage"
    build_release.stage_release(
        stage, bundle=bundle, version="9.9.9", root=ROOT, arch="x86_64"
    )
    assert not (stage / "MIN_GLIBC").exists()
    readme = (stage / "README.txt").read_text(encoding="utf-8")
    assert "Built inside Debian 12 (glibc 2.36, CPython 3.11) for x86_64." in readme


def test_build_release_rejects_incomplete_bundle(tmp_path) -> None:
    bundle = tmp_path / "AstralAtlas"
    bundle.mkdir()
    (bundle / "AstralAtlas").write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit):
        build_release.build_release(
            version="9.9.9",
            arch="x86_64",
            output_dir=tmp_path / "out",
            bundle_dir=bundle,
            no_build_bundle=True,
            work_root=tmp_path / "work",
            root=ROOT,
        )


def test_normalize_arch_and_release_name() -> None:
    assert build_release.normalize_arch("x86_64") == "x86_64"
    assert build_release.normalize_arch("AMD64") == "x86_64"
    assert build_release.normalize_arch("arm64") == "aarch64"
    assert build_release.release_basename("0.8.0", "x86_64") == "astral-atlas-0.8.0-linux-x86_64"


def test_container_build_script_mentions_smoke_switch() -> None:
    assert "--skip-smoke" not in build_release.container_build_script(skip_smoke=False)
    assert "--skip-smoke" in build_release.container_build_script(skip_smoke=True)


def test_version_is_consistent_between_module_and_pyproject() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{__version__}"' in pyproject
    assert __version__ == "0.8.0"


def test_packaging_ships_the_window_helper_and_containerfile() -> None:
    spec = (ROOT / "packaging" / "astral-atlas.spec").read_text(encoding="utf-8")
    assert "window_helper.py" in spec
    assert "portal_helper.py" in spec
    containerfile = ROOT / "packaging" / "Containerfile.bundle"
    assert containerfile.is_file()
    text = containerfile.read_text(encoding="utf-8")
    assert "debian:12" in text
    assert "libpython3.11" in text
    assert "binutils" in text
    assert "window_helper.py" in (ROOT / "scripts" / "build_bundle.py").read_text(encoding="utf-8")


def test_docs_cover_the_linux_release() -> None:
    install = (ROOT / "docs" / "INSTALL.md").read_text(encoding="utf-8")
    for needle in (
        "./install.sh",
        "astral-atlas --doctor",
        "--browser",
        "--uninstall",
        "--purge",
        "~/.local/opt/astral-atlas",
        "~/.local/share/astral-atlas",
        "glibc",
    ):
        assert needle in install, needle
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/INSTALL.md" in readme
    assert "scripts/build_release.py" in readme
    setup = (ROOT / "docs" / "SETUP.md").read_text(encoding="utf-8")
    assert "build_release.py" in setup
    assert "system_env" in setup


def test_release_archive_documents_the_mit_license() -> None:
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert license_text.startswith("MIT License")
    bundle_readme = (ROOT / "packaging" / "README-BUNDLE.txt").read_text(encoding="utf-8")
    assert "docs/ASSETS.md" in bundle_readme


def test_host_fallback_runs_local_bundle_when_container_unavailable(monkeypatch, tmp_path) -> None:
    calls: list[bool] = []

    def fake_build_release(**kwargs):
        calls.append(kwargs["use_container"])
        if kwargs["use_container"]:
            raise build_release.ContainerUnavailable("podman tidak ada")
        return tmp_path / "x.tar.gz", tmp_path / "x.sha256", "deadbeef"

    monkeypatch.setattr(build_release, "build_release", fake_build_release)
    assert build_release.main(["--host-fallback", "--skip-smoke"]) == 0
    assert calls == [True, False]


def test_without_host_fallback_container_failure_is_an_error(monkeypatch) -> None:
    def fake_build_release(**kwargs):
        raise build_release.ContainerUnavailable("podman tidak ada")

    monkeypatch.setattr(build_release, "build_release", fake_build_release)
    with pytest.raises(SystemExit) as caught:
        build_release.main([])
    assert "podman" in str(caught.value)


def test_release_workflow_uses_host_fallback_flag() -> None:
    text = (ROOT / ".github" / "workflows" / "release-linux.yml").read_text(encoding="utf-8")
    assert "scripts/build_release.py --host-fallback" in text
    assert "MIN_GLIBC" in text
