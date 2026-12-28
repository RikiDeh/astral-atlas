"""Tests for the Kuro asset importer's marker icon downloader (no network)."""

from __future__ import annotations

from pathlib import Path

from scripts import import_kuro_assets as importer

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"fake"


def test_download_marker_icons_fetches_missing_and_skips_cached(monkeypatch, tmp_path) -> None:
    manifest = {
        "formatVersion": 1,
        "icons": {
            "310000620": "icons/icon-0000.png",
            "310000630": "icons/icon-0001.png",
        },
    }
    icons = tmp_path / "marker_icons"
    icons.mkdir()
    (icons / "310000620.png").write_bytes(PNG_BYTES)
    fetched: list[str] = []

    def fake_fetch(url: str, timeout: int = 30) -> bytes:
        fetched.append(url)
        return PNG_BYTES

    monkeypatch.setattr(importer, "fetch_bytes", fake_fetch)
    report = importer.download_marker_icons(icons, manifest=manifest, workers=2)
    assert report == {"written": 1, "skipped": 1, "failed": 0}
    assert fetched == [
        f"{importer.IMAO_RAW_BASE}/Assets/KuroMap/icons/icon-0001.png"
    ]
    assert (icons / "310000630.png").read_bytes() == PNG_BYTES


def test_download_marker_icons_refresh_refetches_everything(monkeypatch, tmp_path) -> None:
    manifest = {"icons": {"1": "icons/icon-0000.png"}}
    icons = tmp_path / "marker_icons"
    icons.mkdir()
    (icons / "1.png").write_bytes(PNG_BYTES)
    calls: list[str] = []

    def fake_fetch(url: str, timeout: int = 30) -> bytes:
        calls.append(url)
        return PNG_BYTES

    monkeypatch.setattr(importer, "fetch_bytes", fake_fetch)
    report = importer.download_marker_icons(icons, manifest=manifest, refresh=True)
    assert report["written"] == 1 and report["skipped"] == 0
    assert len(calls) == 1


def test_download_marker_icons_ignores_non_png_and_failures(monkeypatch, tmp_path) -> None:
    manifest = {
        "icons": {
            "a": "icons/icon-a.png",
            "b": "icons/icon-b.png",
            "c": "icons/icon-c.png",
        }
    }
    icons = tmp_path / "marker_icons"

    def fake_fetch(url: str, timeout: int = 30) -> bytes:
        if url.endswith("icon-a.png"):
            return PNG_BYTES
        if url.endswith("icon-b.png"):
            return b"<html>404</html>"
        raise OSError("network down")

    monkeypatch.setattr(importer, "fetch_bytes", fake_fetch)
    report = importer.download_marker_icons(icons, manifest=manifest, workers=3)
    assert report == {"written": 1, "skipped": 0, "failed": 2}
    assert (icons / "a.png").is_file()
    assert not (icons / "b.png").exists()
    assert not (icons / "c.png").exists()


def test_download_marker_icons_handles_manifest_without_icons_table(tmp_path) -> None:
    icons = tmp_path / "marker_icons"
    assert importer.download_marker_icons(icons, manifest={"formatVersion": 1}) == {
        "written": 0,
        "skipped": 0,
        "failed": 0,
    }


def test_importer_main_downloads_icons_before_building_type_info(
    monkeypatch, tmp_path
) -> None:
    """The icon manifest is fetched and icons exist before markers are exported."""
    cache = tmp_path / "assets" / "kuro_cache"
    maps = tmp_path / "assets" / "maps"
    icons = tmp_path / "assets" / "marker_icons"
    monkeypatch.setattr(importer, "ROOT", tmp_path)
    order: list[str] = []

    def fake_fetch_json(url: str, cache_path: Path, refresh: bool = False):
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text("{}", encoding="utf-8")
        if "regions.json" in url:
            return {
                "generatedFrom": {"kuroResourceVersion": "test"},
                "regions": [
                    {
                        "id": "jinzhou",
                        "name": "Jinzhou",
                        "frame": 8,
                        "tileBounds": {"minX": 0, "maxX": 0, "minY": 0, "maxY": 0},
                    }
                ],
            }
        if "icon-manifest.json" in url:
            order.append("icon-manifest")
            return {"icons": {"310000620": "icons/icon-0000.png"}}
        return {}

    def fake_download(icons_dir: Path, *, manifest, workers=8, refresh=False):
        order.append(f"icons:{icons_dir.name}:{len(manifest.get('icons', {}))}")
        return {"written": 1, "skipped": 0, "failed": 0}

    def fake_stitch(**kwargs):
        order.append("stitch")
        out = kwargs["out_image"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"")
        return {"width": 1, "height": 1, "validTiles": 1, "stats": {}}

    def fake_export(**kwargs):
        order.append("export")
        return 0

    monkeypatch.setattr(importer, "fetch_cached_json", fake_fetch_json)
    monkeypatch.setattr(importer, "download_marker_icons", fake_download)
    monkeypatch.setattr(importer, "stitch_region", fake_stitch)
    monkeypatch.setattr(importer, "export_region_markers", fake_export)
    monkeypatch.setattr(importer, "load_scene_origins", lambda data: {})
    monkeypatch.setattr(importer, "build_filter_lookup", lambda data: {})
    monkeypatch.setattr(importer, "build_zh_to_en_map", lambda cache_dir, refresh=False: {})
    monkeypatch.setattr(importer, "build_type_info", lambda *a, **k: {})
    assert importer.main(["--region", "jinzhou", "--workers", "1"]) == 0
    assert order.index("icon-manifest") < order.index("icons:marker_icons:1")
    assert order.index("icons:marker_icons:1") < order.index("stitch")
    assert cache.is_dir()
    assert maps.is_dir()
    assert icons == tmp_path / "assets" / "marker_icons"


def test_fetch_bytes_retries_transient_http_errors(monkeypatch) -> None:
    import io
    import urllib.error

    calls = {"count": 0}

    def fake_urlopen(request, timeout=30):
        calls["count"] += 1
        if calls["count"] == 1:
            raise urllib.error.HTTPError(request.full_url, 503, "busy", {}, None)
        return io.BytesIO(b"payload")

    monkeypatch.setattr(importer.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(importer.time, "sleep", lambda _seconds: None)
    assert importer.fetch_bytes("https://example.invalid/a") == b"payload"
    assert calls["count"] == 2
