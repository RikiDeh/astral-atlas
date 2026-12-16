"""Tests for the marker catalog (group labels, names, icons)."""

from __future__ import annotations

import json
from pathlib import Path

from tracker.marker_catalog import (
    TypeInfo,
    build_type_info,
    group_label,
    has_cjk,
    icon_ids,
    load_zh_to_en,
)

FILTERS = {
    "Kuro Map Sync - 大地图-敌人": {
        "310000620": {"zh-CN": "残星·深海造匠", "en-US": "310000620"},
        "SP_IconMonsterHead_105_UI": {"zh-CN": "破霜猎手", "en-US": "SP_IconMonsterHead_105_UI"},
    },
    "Kuro Map Sync - 大地图-采集物": {
        "T_IconC_SM_Gat_19A_UI": {"zh-CN": "植珀", "en-US": "T_IconC_SM_Gat_19A_UI"},
    },
    "Kuro Map Sync - 大地图-BOSS": {
        "310001000": {"zh-CN": "霁息兽尊·身", "en-US": "霁息兽尊·身"},
    },
}


def test_group_label_translates_known_groups() -> None:
    assert group_label("Kuro Map Sync - 大地图-敌人") == "Enemies"
    assert group_label("Kuro Map Sync - 大地图-采集物") == "Gatherables"
    assert group_label("Kuro Map Sync - 大地图-BOSS") == "Bosses"
    assert group_label("Something-Else") == "Else"
    assert group_label("") == "Marks"


def test_has_cjk() -> None:
    assert has_cjk("植珀")
    assert not has_cjk("Plantamber")
    assert not has_cjk("")


def test_build_type_info_prefers_real_english() -> None:
    info = build_type_info(FILTERS, {"植珀": "Plantamber"}, {"T_IconC_SM_Gat_19A_UI"})
    assert len(info) == 4

    gatherable = info["T_IconC_SM_Gat_19A_UI"]
    assert gatherable.group == "Gatherables"
    assert gatherable.name_en == "Plantamber"
    assert gatherable.label == "Plantamber"
    assert gatherable.icon == "icons/T_IconC_SM_Gat_19A_UI.png"

    # A numeric placeholder en-US is not a name.
    enemy = info["310000620"]
    assert enemy.group == "Enemies"
    assert enemy.name_en is None
    assert enemy.label == "残星·深海造匠"
    assert enemy.icon is None

    # A Chinese en-US entry is kept as-is (it is still the best name).
    boss = info["310001000"]
    assert boss.name_en == "霁息兽尊·身"
    assert boss.icon is None


def test_type_info_label_falls_back_to_id() -> None:
    bare = TypeInfo("123", "Enemies", "", None, None)
    assert bare.label == "123"


def test_load_zh_to_en_reads_cached_textmaps(tmp_path: Path) -> None:
    textmaps = tmp_path / "textmaps"
    textmaps.mkdir()
    (textmaps / "item_info_zh.json").write_text(
        json.dumps([{"Id": 1, "Content": "植珀"}, {"Id": 2, "Content": "珍珠草"}]),
        encoding="utf-8",
    )
    (textmaps / "item_info_en.json").write_text(
        json.dumps([{"Id": 1, "Content": "Plantamber"}, {"Id": 2, "Content": "Pearl Grass"}]),
        encoding="utf-8",
    )
    assert load_zh_to_en(tmp_path) == {"植珀": "Plantamber", "珍珠草": "Pearl Grass"}
    assert load_zh_to_en(tmp_path / "missing") == {}


def test_icon_ids_lists_pngs(tmp_path: Path) -> None:
    assert icon_ids(tmp_path) == set()
    (tmp_path / "a.png").write_bytes(b"x")
    (tmp_path / "b.png").write_bytes(b"x")
    (tmp_path / "c.txt").write_text("no")
    assert icon_ids(tmp_path) == {"a", "b"}
