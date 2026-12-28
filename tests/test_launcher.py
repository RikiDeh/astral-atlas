"""Tests for the Linux launcher installer and its desktop entry."""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Linux desktop launcher (.desktop entry)"
)


@pytest.fixture(scope="module")
def launcher():
    path = ROOT / "scripts" / "install_launcher.py"
    spec = importlib.util.spec_from_file_location("install_launcher", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_checkout(tmp_path: Path) -> tuple[Path, Path]:
    """A tiny repo tree so the installer never needs the real npm build."""
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "run_desktop.py").write_text("", encoding="utf-8")
    (root / "packaging").mkdir()
    shutil.copy2(
        ROOT / "packaging" / "astral-atlas.desktop.in",
        root / "packaging" / "astral-atlas.desktop.in",
    )
    shutil.copytree(ROOT / "packaging" / "icons", root / "packaging" / "icons")
    (root / "web" / "dist").mkdir(parents=True)
    (root / "web" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
    venv_python = root / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("#!/bin/sh\n", encoding="utf-8")
    return root, venv_python


def test_exec_quote_escapes_reserved_characters(launcher) -> None:
    quoted = launcher.exec_quote('/tmp/my app/"weird"$`\\')
    assert quoted.startswith('"') and quoted.endswith('"')
    assert '\\"' in quoted and "\\$" in quoted and "\\`" in quoted
    assert "/tmp/my app/" in quoted


def test_default_python_prefers_the_project_venv(launcher, tmp_path) -> None:
    root, venv_python = _fake_checkout(tmp_path)
    assert launcher.default_python(root) == venv_python
    assert launcher.default_python(tmp_path / "empty") == Path(sys.executable)


def test_desktop_value_keeps_spaces_unquoted(launcher) -> None:
    assert launcher.desktop_value("/home/me/My Games/Astral Atlas") == "/home/me/My Games/Astral Atlas"
    assert launcher.desktop_value(r"/tmp/a\b") == r"/tmp/a\\b"
    with pytest.raises(ValueError):
        launcher.desktop_value("bad\nvalue")


def test_render_entry_fills_all_placeholders(launcher) -> None:
    template = (ROOT / "packaging" / "astral-atlas.desktop.in").read_text(encoding="utf-8")
    entry = launcher.render_entry(
        template,
        exec_line=launcher.desktop_exec(Path("/opt/venv/python"), Path("/opt/atlas/run_desktop.py")),
        workdir=Path("/opt/atlas"),
        icon="astral-atlas",
    )
    assert "@" not in entry
    assert 'Exec="/opt/venv/python" "/opt/atlas/run_desktop.py"' in entry
    assert "Path=/opt/atlas" in entry
    assert "Icon=astral-atlas" in entry
    assert "Terminal=false" in entry
    assert "Categories=Game;" in entry
    assert "StartupWMClass=run_desktop.py" in entry
    assert "Actions=overlay;" in entry
    assert "[Desktop Action overlay]" in entry
    assert 'Exec="/opt/venv/python" "/opt/atlas/run_desktop.py" --overlay' in entry


def test_install_writes_entry_and_icons(launcher, tmp_path) -> None:
    root, venv_python = _fake_checkout(tmp_path)
    apps = tmp_path / "data" / "applications"
    icons = tmp_path / "data" / "icons"
    written = launcher.install(
        root=root,
        apps_dir=apps,
        icons_dir=icons,
        build=False,
        install_node_modules=False,
    )
    desktop = apps / "astral-atlas.desktop"
    assert desktop in written and desktop.is_file()
    text = desktop.read_text(encoding="utf-8")
    assert f'Exec="{venv_python}" "{root / "scripts" / "run_desktop.py"}"' in text
    assert f"Path={root}" in text
    assert f"Icon={icons / 'hicolor' / '256x256' / 'apps' / 'astral-atlas.png'}" in text
    assert (icons / "hicolor" / "scalable" / "apps" / "astral-atlas.svg").is_file()
    for size in launcher.ICON_SIZES:
        assert (
            icons / "hicolor" / f"{size}x{size}" / "apps" / "astral-atlas.png"
        ).is_file()

    if shutil.which(launcher.VALIDATE_BINARY):
        assert launcher.validate_entry(text) is None


def test_standard_icon_location_uses_theme_name(launcher, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert launcher.icon_value() == "astral-atlas"
    assert launcher.default_apps_dir() == tmp_path / "applications"
    assert launcher.default_icons_dir() == tmp_path / "icons"


def test_uninstall_removes_entry_and_icons(launcher, tmp_path) -> None:
    root, _python = _fake_checkout(tmp_path)
    apps = tmp_path / "data" / "applications"
    icons = tmp_path / "data" / "icons"
    launcher.install(
        root=root,
        apps_dir=apps,
        icons_dir=icons,
        build=False,
        install_node_modules=False,
    )
    removed = launcher.uninstall(apps_dir=apps, icons_dir=icons)
    assert (apps / "astral-atlas.desktop") in removed
    assert not (apps / "astral-atlas.desktop").exists()
    assert not (icons / "hicolor" / "scalable" / "apps" / "astral-atlas.svg").exists()
    # Removing twice is harmless.
    assert launcher.uninstall(apps_dir=apps, icons_dir=icons) == []


def test_missing_dist_refuses_to_install_without_build(launcher, tmp_path) -> None:
    root, _python = _fake_checkout(tmp_path)
    (root / "web" / "dist" / "index.html").unlink()
    with pytest.raises(SystemExit, match="belum dibangun"):
        launcher.ensure_web_build(root, build=False)


def test_refresh_caches_is_best_effort(launcher, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: None)
    launcher.refresh_caches(tmp_path / "apps", tmp_path / "icons")
    assert os.environ.get("PATH") is not None
