"""Tests for the PyInstaller onedir bundle helpers."""

from __future__ import annotations

import os

from scripts import build_bundle


def test_human_size_formats_bytes_and_megabytes() -> None:
    assert build_bundle.human_size(512) == "512 B"
    assert build_bundle.human_size(1024) == "1.0 KB"
    assert build_bundle.human_size(5 * 1024 * 1024) == "5.0 MB"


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
        assert any(relative in problem for problem in problems)


def test_required_layout_never_lists_game_asset_caches() -> None:
    joined = "\n".join(build_bundle.REQUIRED_LAYOUT)
    assert "assets/maps/" not in joined
    assert "/charts/" not in joined
    assert "/tiles/main/" in joined  # built UI tile sample, not the game cache
