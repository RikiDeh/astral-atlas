"""Marker catalog shared by the importer and the web UI.

Every map mark in Kuro's data belongs to a *type* (``310000620``,
``SP_IconMonsterHead_105_UI`` ...). The official map groups those types into
filter groups (enemies, bosses, NPCs, domains, exploration, gatherables,
elites, collectibles), and each type has its own icon.

The importer previously flattened everything into seven guessed categories
(``Chest``, ``Echo`` ...) which threw away most of the information: 1595 of
2531 Lahai marks ended up as ``Other``. This catalog keeps the original type
id, so the UI can show the real group, the real icon and the English name
whenever one is available.

Sources (downloaded locally, never committed):

* ``assets/kuro_cache/filter-items.json`` - type id -> zh/en name, grouped.
* ``assets/marker_icons/<type>.png`` - one icon per type.
* ``assets/kuro_cache/textmaps/item_info_*.json`` - zh <-> en for gatherables.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Kuro's filter group names (the trailing part after the last dash) mapped to
# concise English labels. Unknown groups fall back to a tidied original name.
GROUP_LABELS: dict[str, str] = {
    "敌人": "Enemies",
    "BOSS": "Bosses",
    "NPC": "NPCs",
    "副本挑战": "Domains",
    "地图探索": "Exploration",
    "采集物": "Gatherables",
    "强敌": "Elites",
    "收集道具": "Collectibles",
}

_UNKNOWN_GROUP = "Marks"

_CJK = re.compile(r"[\u3400-\u9fff]")


def has_cjk(text: str) -> bool:
    return bool(_CJK.search(text or ""))


@dataclass(frozen=True)
class TypeInfo:
    """One marker type as the UI needs it."""

    type_id: str
    group: str
    name_zh: str
    name_en: str | None
    icon: str | None

    @property
    def label(self) -> str:
        """Best display name: English when known, otherwise the Chinese one."""
        if self.name_en:
            return self.name_en
        return self.name_zh or self.type_id


def group_label(raw_group: str) -> str:
    tail = raw_group.rsplit("-", 1)[-1].strip()
    return GROUP_LABELS.get(tail, tail or _UNKNOWN_GROUP)


def build_type_info(
    filter_items: dict[str, Any],
    zh_to_en: dict[str, str] | None = None,
    icons: Iterable[str] | None = None,
) -> dict[str, TypeInfo]:
    """Flatten Kuro's grouped filter table into ``type id -> TypeInfo``."""
    zh_to_en = zh_to_en or {}
    icon_ids = set(icons or ())
    result: dict[str, TypeInfo] = {}
    for raw_group, items in filter_items.items():
        if not isinstance(items, dict):
            continue
        group = group_label(raw_group)
        for type_id, value in items.items():
            if not isinstance(value, dict):
                continue
            zh = str(value.get("zh-CN") or "").strip()
            en = str(value.get("en-US") or "").strip()
            if not en or en == type_id or en.isdigit():
                en = zh_to_en.get(zh) or None
            result[type_id] = TypeInfo(
                type_id=type_id,
                group=group,
                name_zh=zh,
                name_en=en,
                icon=f"icons/{type_id}.png" if type_id in icon_ids else None,
            )
    return result


def load_zh_to_en(cache_dir: Path) -> dict[str, str]:
    """Build a Chinese -> English name map from the cached game textmaps."""
    zh_path = cache_dir / "textmaps" / "item_info_zh.json"
    en_path = cache_dir / "textmaps" / "item_info_en.json"
    try:
        zh_rows = json.loads(zh_path.read_text(encoding="utf-8"))
        en_rows = json.loads(en_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    en_by_id = {
        row.get("Id"): row.get("Content")
        for row in en_rows
        if isinstance(row, dict)
    }
    mapping: dict[str, str] = {}
    for row in zh_rows:
        if not isinstance(row, dict):
            continue
        zh = row.get("Content")
        en = en_by_id.get(row.get("Id"))
        if zh and en and zh != en:
            mapping[str(zh)] = str(en)
    return mapping


def icon_ids(icons_dir: Path) -> set[str]:
    if not icons_dir.is_dir():
        return set()
    return {path.stem for path in icons_dir.glob("*.png")}
