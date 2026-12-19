"""Path resolution for source checkouts and frozen bundles."""

from __future__ import annotations

import sys

from tracker import paths


def test_source_checkout_uses_the_repository_root() -> None:
    assert not paths.is_frozen()
    assert paths.bundle_root() == paths.source_root()
    assert (paths.source_root() / "pyproject.toml").is_file()
    assert paths.data_path("assets", "models") == paths.source_root() / "assets" / "models"


def test_frozen_bundle_uses_meipass(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert paths.is_frozen()
    assert paths.bundle_root() == tmp_path
    assert (
        paths.data_path("assets", "appsample_cache", "maps")
        == tmp_path / "assets" / "appsample_cache" / "maps"
    )


def test_frozen_bundle_without_meipass_falls_back_to_executable_dir(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    executable = tmp_path / "AstralAtlas"
    monkeypatch.setattr(sys, "executable", str(executable))
    assert paths.bundle_root() == tmp_path
