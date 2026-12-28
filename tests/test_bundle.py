"""Tests for the PyInstaller onedir bundle helpers."""

from __future__ import annotations

import hashlib
import os
import sys
import types
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import build_bundle

ROOT = Path(__file__).resolve().parents[1]


def test_human_size_formats_bytes_and_megabytes() -> None:
    assert build_bundle.human_size(512) == "512 B"
    assert build_bundle.human_size(1024) == "1.0 KB"
    assert build_bundle.human_size(5 * 1024 * 1024) == "5.0 MB"


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks needs Windows privileges")
def test_dir_size_does_not_follow_symlinks(tmp_path) -> None:
    internal = tmp_path / "internal"
    internal.mkdir()
    target = internal / "real.bin"
    target.write_bytes(b"x" * 4096)
    os.symlink("real.bin", internal / "link.bin")
    assert build_bundle.dir_size(tmp_path) == 4096


def test_verify_layout_accepts_complete_bundle(tmp_path) -> None:
    bundle = tmp_path / build_bundle.BUNDLE_NAME
    for relative in build_bundle.REQUIRED_LAYOUT:
        path = bundle / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"ok")
    assert build_bundle.verify_layout(bundle) == []


def test_verify_layout_reports_missing_and_forbidden_assets(tmp_path) -> None:
    bundle = tmp_path / build_bundle.BUNDLE_NAME
    for relative in build_bundle.REQUIRED_LAYOUT:
        if relative.endswith("index.html"):
            continue
        path = bundle / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"ok")
    for relative in build_bundle.FORBIDDEN_LAYOUT:
        path = bundle / relative
        path.mkdir(parents=True, exist_ok=True)
    problems = build_bundle.verify_layout(bundle)
    assert any("index.html" in problem for problem in problems)
    for relative in build_bundle.FORBIDDEN_LAYOUT:
        # Paths in the report use the native separator; compare normalized.
        expected = str(Path(relative))
        assert any(expected in problem for problem in problems)


def test_required_layout_never_lists_game_asset_caches() -> None:
    joined = "\n".join(build_bundle.REQUIRED_LAYOUT)
    assert "assets/maps/" not in joined
    assert "/charts/" not in joined
    assert "/tiles/main/" in joined  # built UI tile sample, not the game cache


def test_platform_helpers_choose_the_right_executable_and_readme() -> None:
    assert build_bundle.executable_name("linux") == "AstralAtlas"
    assert build_bundle.executable_name("win32") == "AstralAtlas.exe"
    assert build_bundle.bundle_readme_name("linux") == "README-BUNDLE.txt"
    assert build_bundle.bundle_readme_name("win32") == "README-WINDOWS.txt"
    assert (ROOT / "packaging" / "README-WINDOWS.txt").is_file()
    layout = build_bundle.required_layout("win32")
    assert layout[0] == "AstralAtlas.exe"
    assert layout[1:] == build_bundle.REQUIRED_LAYOUT[1:]


def test_verify_layout_accepts_a_windows_bundle(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(build_bundle.sys, "platform", "win32")
    bundle = tmp_path / build_bundle.BUNDLE_NAME
    for relative in build_bundle.required_layout():
        path = bundle / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"ok")
    assert build_bundle.verify_layout(bundle) == []


def test_min_glibc_version_scans_elf_files_only(tmp_path) -> None:
    bundle = tmp_path / "AstralAtlas"
    bundle.mkdir()
    # A text file mentioning GLIBC symbols must not count.
    (bundle / "README.txt").write_bytes(b"GLIBC_9.99 requires nothing")
    assert build_bundle.min_glibc_version(bundle) is None
    elf = bundle / "_internal" / "libfake.so"
    elf.parent.mkdir(parents=True)
    elf.write_bytes(b"\x7fELF\x02\x01\x01" + b"\x00" * 32 + b"GLIBC_2.17\x00GLIBC_2.39\x00GLIBC_2.2.5\x00")
    assert build_bundle.min_glibc_version(bundle) == "2.39"


def test_write_and_read_build_info_records_builder(monkeypatch, tmp_path) -> None:
    bundle = tmp_path / "AstralAtlas"
    bundle.mkdir()
    monkeypatch.setenv("ASTRAL_CONTAINER_BUILD", "1")
    info = build_bundle.write_build_info(bundle)
    assert info["container"] is True
    assert info["platform"] == sys.platform
    expected_python = f"{sys.version_info.major}.{sys.version_info.minor}"
    assert info["python"] == expected_python
    assert build_bundle.read_build_info(bundle) == info
    # A missing or corrupt build-info is tolerated.
    (bundle / build_bundle.INTERNAL / "build-info.json").write_text("{broken", encoding="utf-8")
    assert build_bundle.read_build_info(bundle) == {}


def test_package_windows_zip_writes_archive_and_checksum(tmp_path) -> None:
    bundle = tmp_path / "AstralAtlas"
    (bundle / "_internal").mkdir(parents=True)
    (bundle / "AstralAtlas.exe").write_bytes(b"MZ fake exe")
    (bundle / "_internal" / "data.bin").write_bytes(b"payload")
    archive, checksum = build_bundle.package_windows_zip(bundle, tmp_path / "out", "1.2.3")
    assert build_bundle.windows_archive_basename("1.2.3") == "astral-atlas-1.2.3-windows-x86_64"
    assert archive.name == "astral-atlas-1.2.3-windows-x86_64.zip"
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
        assert "AstralAtlas/AstralAtlas.exe" in names
        assert "AstralAtlas/_internal/data.bin" in names
        assert zf.read("AstralAtlas/AstralAtlas.exe") == b"MZ fake exe"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert checksum.name == archive.name + ".sha256"
    assert checksum.read_text(encoding="utf-8") == f"{digest}  {archive.name}\n"


def test_windows_zip_flag_refuses_non_windows_host(monkeypatch) -> None:
    monkeypatch.setattr(build_bundle.sys, "platform", "linux")
    with pytest.raises(SystemExit, match="Windows"):
        build_bundle.main(["--windows-zip"])


def _render_spec(monkeypatch, tmp_path, platform_name: str, *, bettercam: bool, with_webview_lib: bool):
    """Execute the PyInstaller spec with stub Analysis/PYZ/EXE/COLLECT."""
    spec_path = ROOT / "packaging" / "astral-atlas.spec"
    webview_root = tmp_path / "webview"
    (webview_root / "js").mkdir(parents=True)
    (webview_root / "js" / "state.js").write_text("//", encoding="utf-8")
    if with_webview_lib:
        (webview_root / "lib").mkdir()
        (webview_root / "lib" / "WebView2Loader.dll").write_bytes(b"dll")
    fake_webview = types.ModuleType("webview")
    fake_webview.__file__ = str(webview_root / "__init__.py")
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    import importlib.util

    real_find_spec = importlib.util.find_spec

    def fake_find_spec(name, *args, **kwargs):
        if name == "bettercam":
            return object() if bettercam else None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)
    if bettercam:
        hooks = types.ModuleType("PyInstaller.utils.hooks")
        hooks.collect_all = lambda name: (
            [(f"{name}.dll", name)],
            [f"{name}.pyd"],
            [name, f"{name}.mod"],
        )
        utils = types.ModuleType("PyInstaller.utils")
        utils.hooks = hooks
        pyinstaller = types.ModuleType("PyInstaller")
        pyinstaller.utils = utils
        monkeypatch.setitem(sys.modules, "PyInstaller", pyinstaller)
        monkeypatch.setitem(sys.modules, "PyInstaller.utils", utils)
        monkeypatch.setitem(sys.modules, "PyInstaller.utils.hooks", hooks)

    captured: dict[str, dict] = {}

    def stub(name):
        def factory(*args, **kwargs):
            captured[name] = {"args": args, "kwargs": kwargs}
            return SimpleNamespace(pure=["pure"], scripts=["script"], binaries=[], datas=[])

        return factory

    monkeypatch.setattr(sys, "platform", platform_name)
    namespace = {
        "__name__": "astral_atlas_spec",
        "SPECPATH": str(ROOT / "packaging"),
        "Analysis": stub("Analysis"),
        "PYZ": stub("PYZ"),
        "EXE": stub("EXE"),
        "COLLECT": stub("COLLECT"),
    }
    exec(compile(spec_path.read_text(encoding="utf-8"), str(spec_path), "exec"), namespace)
    return captured


def test_spec_windows_branch_embeds_webview2_and_optional_bettercam(monkeypatch, tmp_path) -> None:
    captured = _render_spec(monkeypatch, tmp_path, "win32", bettercam=True, with_webview_lib=True)
    analysis = captured["Analysis"]["kwargs"]
    hidden = analysis["hiddenimports"]
    assert "webview.platforms.winforms" in hidden
    assert "webview.platforms.edgechromium" in hidden
    assert "mss" in hidden and "bettercam" in hidden and "bettercam.mod" in hidden
    assert "webview.platforms.gtk" not in hidden
    destinations = [dest for _src, dest in analysis["datas"]]
    assert "webview/lib" in destinations and "bettercam" in destinations
    assert analysis["binaries"] == ["bettercam.pyd"]
    assert captured["EXE"]["kwargs"]["name"] == "AstralAtlas"

    captured = _render_spec(
        monkeypatch, tmp_path / "no-lib", "win32", bettercam=False, with_webview_lib=False
    )
    hidden = captured["Analysis"]["kwargs"]["hiddenimports"]
    assert "bettercam" not in hidden
    assert "webview/lib" not in [dest for _src, dest in captured["Analysis"]["kwargs"]["datas"]]


def test_spec_linux_branch_keeps_gtk_portal_and_no_windows_dlls(monkeypatch, tmp_path) -> None:
    captured = _render_spec(monkeypatch, tmp_path, "linux", bettercam=False, with_webview_lib=True)
    analysis = captured["Analysis"]["kwargs"]
    hidden = analysis["hiddenimports"]
    assert "webview.platforms.gtk" in hidden
    assert "jeepney" in hidden and "jeepney.io.blocking" in hidden
    assert "webview.platforms.winforms" not in hidden
    assert "webview/lib" not in [dest for _src, dest in analysis["datas"]]
    assert captured["COLLECT"]["kwargs"]["name"] == "AstralAtlas"
