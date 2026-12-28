"""Tests for the appsample asset updater's parsers (no network)."""

from __future__ import annotations

from scripts import update_appsample_assets as up

APP_JS = r"""
var i=JSON.parse('{"en":{"z1":"Resonance Nexus","z7":"Chest / Tidal Heritages","z101":"Belle Poppy","z162":"Gloom Slough","z401":"Scarletthorn"}}'),
o=JSON.parse('{"en":{"z201":"Vanguard Junrock","z251":"Exile Member","z252":"Glacio Dreadmane"},"zh":{"z201":"\u5148\u950b","z235":"\uac08\uae30\ubcbd\ub300\xb7\uc554\ud751"}}');
var a=JSON.parse('{"zh":{},"en":{"1":"Huanglong","2":"Tethys\' Deep","35":"Mengzhou"},"pt":{}}');
d={1:{mid:1,wid:1,url:"https://game-cdn.appsample.com/ww/map-main/v13-rc1/{z}/tile-{x}_{y}.jpg",urlPrefetch:[],key:"main",zoom:13,mobiZoom:11,minZoom:11,maxZoom:15,zoomSnap:.5,tileBounds:{10:{minX:-2,maxX:1,minY:-2,maxY:1},15:{minX:-15,maxX:36,minY:-31,maxY:25}},category:(()=>{let e=["z162","z101"];return{featured:["z1","z7"],battle:["z251"],material:e,mineral:["z401"],message1:["hello"],others:Array(63).fill(0).map((e,t)=>"z".concat(101+t)).filter(t=>!e.includes(t)),monster:Object.keys(o.en).filter(e=>"z251"!==e)}})(),topHtml:"x"},2:{mid:2,wid:1,url:"https://game-cdn.appsample.com/ww/map-black-shores/tethys-deep/{z}/tile-{x}_{y}.jpg",urlPrefetch:[],key:"tethys-deep",zoom:10,mobiZoom:10,minZoom:10,maxZoom:12,zoomSnap:.5,category:{featured:["z1"]}}}
"""


def test_js_unescape_decodes_js_escapes() -> None:
    assert up.js_unescape(r"\x41\u0042\n\'") == "AB\n'"
    assert up.js_unescape(r"plain") == "plain"
    # Middle-dot escape from the site's monster table.
    assert up.js_unescape(r"\xb7") == "·"


def test_parse_region_names_reads_the_embedded_json() -> None:
    names = up.parse_region_names(APP_JS)
    assert names == {"1": "Huanglong", "2": "Tethys' Deep", "35": "Mengzhou"}


def test_parse_monster_names_reads_the_second_blob() -> None:
    names = up.parse_monster_names(APP_JS)
    assert names == {
        "z201": "Vanguard Junrock",
        "z251": "Exile Member",
        "z252": "Glacio Dreadmane",
    }


def test_parse_map_configs_extracts_urls_zooms_and_bounds() -> None:
    configs = up.parse_map_configs(APP_JS)
    assert set(configs) == {"1", "2"}
    main = configs["1"]
    assert main["key"] == "main"
    assert main["url"].endswith("/ww/map-main/v13-rc1/{z}/tile-{x}_{y}.jpg")
    assert (main["minZoom"], main["maxZoom"], main["zoom"]) == (11, 15, 13)
    assert main["tileBounds"]["10"] == {"minX": -2, "maxX": 1, "minY": -2, "maxY": 1}
    assert main["tileBounds"]["15"]["maxY"] == 25
    assert configs["2"]["tileBounds"] is None


def test_parse_map_categories_handles_literal_and_iife_forms() -> None:
    categories = up.parse_map_categories(APP_JS, up.parse_monster_names(APP_JS))
    main = categories["1"]["category"]
    assert main["featured"] == ["z1", "z7"]
    assert main["battle"] == ["z251"]
    # ``material: e`` resolves the local array variable.
    assert main["material"] == ["z162", "z101"]
    assert main["mineral"] == ["z401"]
    # Array(63).fill(0).map((e,t)=>"z".concat(101+t)) minus material.
    assert "z101" not in main["others"]
    assert "z102" in main["others"] and "z163" in main["others"]
    # Object.keys(o.en) minus z251.
    assert main["monster"] == ["z201", "z252"]
    # Literal form for the second map.
    assert categories["2"]["category"] == {"featured": ["z1"]}


def test_parse_map_categories_without_monster_blob_leaves_monster_out() -> None:
    categories = up.parse_map_categories(APP_JS, None)
    assert "monster" not in categories["1"]["category"]


def test_refresh_metadata_dry_run_does_not_touch_the_cache(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(up, "fetch_marker_bundle", lambda: ({"data": [[1]]}, "https://mirror"))
    monkeypatch.setattr(up, "fetch_json", lambda url, timeout=40.0: {"en": {"z1": "Nexus"}})
    monkeypatch.setattr(
        up,
        "fetch_text",
        lambda url, timeout=40.0: (
            '<script src="/_next/static/chunks/pages/_app-abc.js"></script>'
            if url.endswith("/")
            else APP_JS
        ),
    )
    report = up.refresh_metadata(tmp_path, dry_run=True)
    assert report["maps"] == 2
    assert report["markers"] == 1
    assert report["marker_types"] == 4  # 1 from API + 3 monster names
    assert report["files"] == []
    assert list(tmp_path.iterdir()) == []


def test_refresh_metadata_writes_all_cache_files(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(up, "fetch_marker_bundle", lambda: ({"data": []}, "https://mirror"))
    monkeypatch.setattr(up, "fetch_json", lambda url, timeout=40.0: {"en": {"z1": "Nexus"}})
    monkeypatch.setattr(
        up,
        "fetch_text",
        lambda url, timeout=40.0: (
            '<script src="/_next/static/chunks/pages/_app-abc.js"></script>'
            if url.endswith("/")
            else APP_JS
        ),
    )
    report = up.refresh_metadata(tmp_path)
    assert sorted(report["files"]) == sorted(
        [
            "markers_all.v3.json",
            "map_configs.json",
            "marker_names.json",
            "region_names.json",
            "map_categories.json",
        ]
    )
    for name in report["files"]:
        assert (tmp_path / name).is_file()
    import json

    names = json.loads((tmp_path / "marker_names.json").read_text(encoding="utf-8"))
    assert names["z201"] == "Vanguard Junrock"
    assert names["z1"] == "Nexus"


def test_refresh_metadata_errors_when_no_map_table(monkeypatch) -> None:
    monkeypatch.setattr(up, "fetch_marker_bundle", lambda: ({"data": []}, "https://mirror"))
    monkeypatch.setattr(up, "fetch_json", lambda url, timeout=40.0: {"en": {}})
    monkeypatch.setattr(
        up,
        "fetch_text",
        lambda url, timeout=40.0: (
            '<script src="/_next/static/chunks/pages/_app-abc.js"></script>'
            if url.endswith("/")
            else "no map table here"
        ),
    )
    try:
        up.refresh_metadata(None)  # type: ignore[arg-type]
    except up.UpdateError as exc:
        assert "map table" in str(exc)
    else:
        raise AssertionError("expected UpdateError")


def test_run_pipeline_dry_run_never_executes(monkeypatch) -> None:
    called: list[list[str]] = []

    def fake_run(command, **kwargs):
        called.append(command)
        raise AssertionError("dry run must not execute")

    monkeypatch.setattr(up.subprocess, "run", fake_run)
    assert up.run_pipeline(1, dry_run=True) == 0
    assert called == []


def test_pipeline_lists_the_expected_scripts() -> None:
    scripts = [script for _label, script, _args in up.PIPELINE]
    assert scripts == [
        "scripts/import_appsample.py",
        "scripts/fetch_appsample_tiles.py",
        "scripts/align_appsample_regions.py",
        "scripts/build_web_regions.py",
    ]


def test_appsample_catalog_and_tile_slugs_stay_in_sync() -> None:
    from scripts import build_web_regions, fetch_appsample_tiles

    catalog_mids = {mid for _slug, mid, _kind in build_web_regions.CATALOG}
    assert set(fetch_appsample_tiles.SLUGS) == catalog_mids
    assert set(fetch_appsample_tiles.SLUGS.values()) == {
        slug for slug, _mid, _kind in build_web_regions.CATALOG
    }


def test_fetch_text_retries_transient_http_errors(monkeypatch) -> None:
    import io
    import urllib.error

    calls = {"count": 0}

    def fake_urlopen(request, timeout=40.0):
        calls["count"] += 1
        if calls["count"] == 1:
            raise urllib.error.HTTPError(request.full_url, 503, "busy", {}, None)
        return io.BytesIO(b"ok")

    monkeypatch.setattr(up.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(up.time, "sleep", lambda _seconds: None)
    assert up.fetch_text("https://example.invalid/x") == "ok"
    assert calls["count"] == 2


def test_fetch_tile_does_not_cache_transient_failure(monkeypatch, tmp_path) -> None:
    from scripts import fetch_appsample_tiles as tiles

    def fake_urlopen(request, timeout=25):
        raise OSError("temporary CDN failure")

    monkeypatch.setattr(tiles.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(tiles.time, "sleep", lambda _seconds: None)
    dest = tmp_path / "x.jpg"
    assert tiles.fetch_tile("https://example.invalid/x.jpg", dest) is None
    assert not dest.exists()
