"""Path resolution for source checkouts and frozen bundles."""

from __future__ import annotations

import sys

import pytest

from tracker import paths

linux_only = pytest.mark.skipif(
    sys.platform == "win32", reason="LD_LIBRARY_PATH isolation is Linux/PyInstaller only"
)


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


def test_system_python_env_passes_through_in_source(monkeypatch) -> None:
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/custom/lib")
    assert paths.system_python_env()["LD_LIBRARY_PATH"] == "/custom/lib"


@linux_only
def test_system_python_env_restores_original_library_path_in_frozen(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "_internal"), raising=False)
    env = {
        "LD_LIBRARY_PATH": f"{tmp_path / '_internal'}:/custom/lib",
        "LD_LIBRARY_PATH_ORIG": "/custom/lib",
    }
    cleaned = paths.system_python_env(env)
    assert cleaned["LD_LIBRARY_PATH"] == "/custom/lib"

    empty_orig = paths.system_python_env(
        {"LD_LIBRARY_PATH": str(tmp_path / "_internal"), "LD_LIBRARY_PATH_ORIG": ""}
    )
    assert "LD_LIBRARY_PATH" not in empty_orig


@linux_only
def test_system_python_env_strips_bundle_dirs_without_orig(monkeypatch, tmp_path) -> None:
    internal = tmp_path / "_internal"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    env = {"LD_LIBRARY_PATH": f"{internal}:{internal / 'sub'}:/custom/lib"}
    assert paths.system_python_env(env)["LD_LIBRARY_PATH"] == "/custom/lib"

    only_bundle = paths.system_python_env({"LD_LIBRARY_PATH": str(internal)})
    assert "LD_LIBRARY_PATH" not in only_bundle
    assert "LD_LIBRARY_PATH" not in paths.system_python_env({})
