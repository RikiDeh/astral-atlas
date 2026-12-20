"""Sanity checks for the GitHub Actions workflows and license files."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def _read(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def test_ci_runs_lint_and_tests_on_linux() -> None:
    text = _read("ci.yml")
    assert "ruff check ." in text
    assert "pytest -q" in text
    assert "ubuntu-24.04" in text
    assert "python-version" in text
    assert "bash -n packaging/install.sh" in text
    assert "shellcheck" in text
    assert "npm run build" in text
    assert "npm test" in text


def test_release_workflow_builds_and_attaches_the_archive() -> None:
    text = _read("release-linux.yml")
    assert 'tags: ["v*"]' in text
    assert "scripts/build_release.py" in text
    assert "scripts/fetch_ctc_model.py" in text
    assert "scripts/update_appsample_assets.py --run" in text
    assert "scripts/import_kuro_assets.py --region all" in text
    assert "sha256sum -c" in text
    assert '"$tmp/home/.local/opt/astral-atlas/install.sh" --uninstall' in text
    assert "desktop-file-validate" in text
    assert "softprops/action-gh-release" in text
    assert "astral-atlas-*-linux-x86_64.tar.gz" in text


def test_license_is_mit_with_third_party_notes() -> None:
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert license_text.startswith("MIT License")
    assert "Permission is hereby granted" in license_text
    assert "GPL-3.0" in license_text
    assert "Kuro Games" in license_text
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = { file = "LICENSE" }' in pyproject
    assets = (ROOT / "docs" / "ASSETS.md").read_text(encoding="utf-8")
    assert "MIT (lihat `LICENSE`)" in assets
