"""Map the game's on-screen world coordinates onto a stitched region map.

The in-game overlays we read (via OCR) expose the UE world coordinates in
centimetres, e.g. ``-7194,-879,-224``. The Kuro markers and stitched tile maps
use ``raw`` coordinates that are 100× larger, so the importer's transform is::

    game_x = displayed_x - origin_x / 100
    game_y = displayed_y - origin_y / 100
    tile_x = game_x / 850 + 1
    px_x   = (tile_x - min_x) * 1024

Only the overworld (scene/frame 8) is handled here; it shares a single origin
for every region, while each region keeps its own tile bounds.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

# UE world origin shared by every overworld (frame 8) region, in raw units.
OVERWORLD_ORIGIN = (2474.0, 1957.0)
OVERWORLD_FRAME = 8
VIRTUAL_MAP_SIZE = 850.0
TILE_SIZE = 1024

# Per-scene origins (raw units) used by the importer's tile transform. The
# overworld shares one origin; each sub-map (domain) has its own from the Kuro
# scene calibrations, with the IMao defaults for scenes not in that file.
SCENE_ORIGINS: dict[int, tuple[float, float]] = {
    8: (2474.0, 1957.0),
    900: (8593.004842739658, 1408.620887208053),  # Tethys
    902: (-3.5217144866560375, -2.458652236233206),  # LowerVault
    903: (2433.0, 9030.0),  # Avinoleum
    905: (7437.0, 13783.0),  # Fabricatorium
    906: (21662.081855483, 13138.6943378055),  # Lahai
    909: (-0.4373679618184383, 0.23849610389572717),  # Darkplain
    910: (-1.831443100381179, -1.8498374841169039),  # TimeRiftRuins
    912: (-0.12683567584804223, -0.5113142362267098),  # MengshuTianluo
}

_COORD_RE = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)"
)


class CoordinateError(RuntimeError):
    """Raised when a coordinate cannot be parsed or mapped."""


@dataclass(frozen=True)
class WorldCoordinate:
    """The three numbers read from the game overlay (centimetres)."""

    x: float
    y: float
    z: float


@dataclass(frozen=True)
class RegionMeta:
    region: str
    frame: int
    min_x: int
    max_x: int
    min_y: int
    max_y: int
    width: int
    height: int

    @classmethod
    def from_file(cls, path: Path) -> RegionMeta:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            region=str(data["region"]),
            frame=int(data.get("frame", 0)),
            min_x=int(data["minX"]),
            max_x=int(data["maxX"]),
            min_y=int(data["minY"]),
            max_y=int(data["maxY"]),
            width=int(data["width"]),
            height=int(data["height"]),
        )


@dataclass(frozen=True)
class RegionFix:
    """A world coordinate resolved to pixels inside one region's map."""

    region: str
    x: float  # map pixel (0..width)
    y: float  # map pixel (0..height, y down)
    world: WorldCoordinate


_NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_DATE_RE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}")


def parse_coordinate_text(text: str) -> WorldCoordinate | None:
    """Extract the first ``x,y,z`` triple from OCR text.

    OCR often drops the commas (``-7194-879-224``), so when the comma form is
    absent we fall back to the first three signed numbers in the string. Any
    trailing ``YYYY-MM-DD`` date is stripped first so its parts (e.g. ``2026,
    -12, -15``) are never mistaken for coordinates.
    """
    match = _COORD_RE.search(text)
    if match is not None:
        groups = match.groups()
    else:
        prefix = _DATE_RE.split(text, maxsplit=1)[0]
        numbers = _NUMBER_RE.findall(prefix)
        if len(numbers) < 3:
            return None
        groups = tuple(numbers[:3])
    try:
        x, y, z = (float(group) for group in groups)
    except ValueError:
        return None
    if not all(math.isfinite(value) for value in (x, y, z)):
        return None
    return WorldCoordinate(x=x, y=y, z=z)


def load_overworld_regions(maps_dir: str | Path) -> list[RegionMeta]:
    """Load every overworld (frame 8) region manifest in ``maps_dir``."""
    return [
        meta
        for meta in _load_regions(maps_dir)
        if meta.frame == OVERWORLD_FRAME and meta.region != "overworld"
    ]


def load_all_regions(maps_dir: str | Path) -> list[RegionMeta]:
    """Load every region manifest except the combined 'overworld' master."""
    return [meta for meta in _load_regions(maps_dir) if meta.region != "overworld"]


def _load_regions(maps_dir: str | Path) -> list[RegionMeta]:
    regions: list[RegionMeta] = []
    for path in sorted(Path(maps_dir).glob("*_meta.json")):
        try:
            regions.append(RegionMeta.from_file(path))
        except (KeyError, ValueError, OSError):
            continue
    return regions


def _project(
    coord: WorldCoordinate, meta: RegionMeta, origin: tuple[float, float]
) -> tuple[float, float]:
    game_x = coord.x - origin[0] / 100.0
    game_y = coord.y - origin[1] / 100.0
    px = (game_x / VIRTUAL_MAP_SIZE + 1.0 - meta.min_x) * TILE_SIZE
    py = (-game_y / VIRTUAL_MAP_SIZE + 1.0 - meta.min_y) * TILE_SIZE
    return px, py


def resolve_overworld_fix(
    coord: WorldCoordinate,
    regions: list[RegionMeta],
) -> RegionFix | None:
    """Resolve a world coordinate to the overworld region that contains it."""
    for meta in regions:
        px, py = _project(coord, meta, OVERWORLD_ORIGIN)
        if 0.0 <= px <= meta.width and 0.0 <= py <= meta.height:
            return RegionFix(region=meta.region, x=px, y=py, world=coord)
    return None


def resolve_fix(
    coord: WorldCoordinate,
    regions: list[RegionMeta],
) -> RegionFix | None:
    """Resolve a coordinate across overworld and sub-map regions.

    The OCR only exposes X/Y/Z (no scene id), so we try every region with its
    scene origin, preferring an overworld (frame 8) match. Sub-map matches are
    best-effort and may need per-scene verification.
    """
    overworld: list[RegionFix] = []
    submap: list[RegionFix] = []
    for meta in regions:
        origin = SCENE_ORIGINS.get(meta.frame)
        if origin is None:
            continue
        px, py = _project(coord, meta, origin)
        if 0.0 <= px <= meta.width and 0.0 <= py <= meta.height:
            fix = RegionFix(region=meta.region, x=px, y=py, world=coord)
            (overworld if meta.frame == OVERWORLD_FRAME else submap).append(fix)
    if overworld:
        return overworld[0]
    if submap:
        return submap[0]
    return None


def resolve_text(text: str, maps_dir: str | Path) -> RegionFix | None:
    """Convenience: OCR text -> region fix (or None if unparseable/off-map)."""
    coord = parse_coordinate_text(text)
    if coord is None:
        return None
    return resolve_overworld_fix(coord, load_overworld_regions(maps_dir))
