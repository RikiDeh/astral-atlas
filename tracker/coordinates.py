"""Map the game's on-screen world coordinates onto a stitched region map.

The in-game overlay shows the player's world coordinate directly, e.g.
``-6996,-733,-231``. Kuro's public map tiles use a 850-unit virtual grid with
1024 px tiles, so the authoritative projection (verified against IMAO's
``MapCoordinate::PlayerWorldCoordToImgMapCoord`` and Kuro's ``tileGrid``) is::

    px = (readout_x / 850 + 1 - min_tile_x) * 1024
    py = (max_tile_y + readout_y / 850) * 1024

There is **no** origin subtraction here: the readout already is the world
coordinate that IMAO scales with ``px = coord * 1.205 + map_origin``. The 850 /
1024 constants are that same 1.2047 scale. ``readout_y`` increases southward,
while tile Y increases northward, hence ``max_tile_y + y`` (the top row of the
stitched image is the northernmost tile).

The same tile formula applies to every scene (overworld and sub-maps); only the
tile bounds differ. Scene origins are needed solely when converting Kuro's raw
marker coordinates (``game = (raw - origin) / 100``), not for the tracker.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

OVERWORLD_FRAME = 8
VIRTUAL_MAP_SIZE = 850.0
TILE_SIZE = 1024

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
    # Optional affine HUD (world X/Y) -> chart pixel transform.  appsample
    # charts use this instead of the legacy 850-unit tile grid.  The mask is a
    # small greyscale PNG covering the drawn part of the chart so coordinates
    # in the black margin outside the map art do not match.
    hud_to_chart: tuple[tuple[float, float], tuple[float, float]] | None = None
    hud_to_chart_t: tuple[float, float] | None = None
    mask_path: str | None = None
    scene_region: str | None = None

    @classmethod
    def from_file(cls, path: Path) -> RegionMeta:
        data = json.loads(path.read_text(encoding="utf-8"))
        affine = data.get("hud_to_chart")
        hud_to_chart = None
        hud_to_chart_t = None
        if isinstance(affine, dict):
            matrix = affine.get("A")
            offset = affine.get("t")
            if (
                isinstance(matrix, list)
                and len(matrix) == 2
                and all(isinstance(row, list) and len(row) == 2 for row in matrix)
                and isinstance(offset, list)
                and len(offset) == 2
            ):
                hud_to_chart = (
                    (float(matrix[0][0]), float(matrix[0][1])),
                    (float(matrix[1][0]), float(matrix[1][1])),
                )
                hud_to_chart_t = (float(offset[0]), float(offset[1]))
        mask = data.get("mask")
        mask_path = None
        if isinstance(mask, str) and mask:
            mask_path = str((path.parent / mask).resolve())
        return cls(
            region=str(data["region"]),
            frame=int(data.get("frame", 0)),
            min_x=int(data.get("minX", 0)),
            max_x=int(data.get("maxX", 0)),
            min_y=int(data.get("minY", 0)),
            max_y=int(data.get("maxY", 0)),
            width=int(data["width"]),
            height=int(data["height"]),
            hud_to_chart=hud_to_chart,
            hud_to_chart_t=hud_to_chart_t,
            mask_path=mask_path,
            scene_region=str(data["scene_region"]) if data.get("scene_region") else None,
        )


@dataclass(frozen=True)
class RegionFix:
    """A world coordinate resolved to pixels inside one region's map."""

    region: str
    x: float  # map pixel (0..width)
    y: float  # map pixel (0..height, y down)
    world: WorldCoordinate
    frame: int = 0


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


def game_to_pixel(
    game_x: float,
    game_y: float,
    min_tile_x: int,
    max_tile_y: int,
) -> tuple[float, float]:
    """Project a world coordinate onto a stitched region image.

    Shared by the tracker and the Kuro marker importer so the live dot and the
    markers always use exactly the same transform.
    """
    px = (game_x / VIRTUAL_MAP_SIZE + 1.0 - min_tile_x) * TILE_SIZE
    py = (max_tile_y + game_y / VIRTUAL_MAP_SIZE) * TILE_SIZE
    return px, py


def _project(coord: WorldCoordinate, meta: RegionMeta) -> tuple[float, float]:
    if meta.hud_to_chart is not None and meta.hud_to_chart_t is not None:
        matrix = meta.hud_to_chart
        offset = meta.hud_to_chart_t
        px = matrix[0][0] * coord.x + matrix[0][1] * coord.y + offset[0]
        py = matrix[1][0] * coord.x + matrix[1][1] * coord.y + offset[1]
        return px, py
    return game_to_pixel(coord.x, coord.y, meta.min_x, meta.max_y)


@lru_cache(maxsize=32)
def _load_mask(path: str) -> np.ndarray | None:
    import cv2

    image = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    if image is None or image.size == 0:
        return None
    return image > 127


def _contains(meta: RegionMeta, px: float, py: float) -> bool:
    if not (0.0 <= px <= meta.width and 0.0 <= py <= meta.height):
        return False
    if meta.mask_path:
        mask = _load_mask(meta.mask_path)
        if mask is not None:
            height, width = mask.shape[:2]
            if width > 0 and height > 0:
                ix = min(width - 1, max(0, int(px / meta.width * width)))
                iy = min(height - 1, max(0, int(py / meta.height * height)))
                return bool(mask[iy, ix])
    return True


def resolve_overworld_fix(
    coord: WorldCoordinate,
    regions: list[RegionMeta],
) -> RegionFix | None:
    """Resolve a world coordinate to the overworld region that contains it."""
    for meta in regions:
        px, py = _project(coord, meta)
        if _contains(meta, px, py):
            return RegionFix(
                region=meta.region, x=px, y=py, world=coord, frame=meta.frame
            )
    return None


def resolve_matches(
    coord: WorldCoordinate,
    regions: list[RegionMeta],
    *,
    frame: int | None = None,
) -> list[RegionFix]:
    """Return every region whose bounds contain the coordinate.

    The HUD only exposes X/Y/Z, so sub-map coordinates can overlap the
    overworld bounds (Lahai frame 906 overlaps Frostlands Surface frame 8, for
    example) and sub-maps can overlap each other. Overworld matches come first
    to keep the primary fix deterministic, but all matches are returned so a
    caller/UI can place the dot on the map the player is actually viewing.
    Pass ``frame`` (the region manifest's scene, e.g. 906 for Lahai) to pin
    one scene.
    """
    if frame is not None:
        regions = [meta for meta in regions if meta.frame == frame]
    overworld: list[RegionFix] = []
    submap: list[RegionFix] = []
    for meta in regions:
        px, py = _project(coord, meta)
        if _contains(meta, px, py):
            fix = RegionFix(
                region=meta.region, x=px, y=py, world=coord, frame=meta.frame
            )
            (overworld if meta.frame == OVERWORLD_FRAME else submap).append(fix)
    return overworld + submap


def resolve_fix(
    coord: WorldCoordinate,
    regions: list[RegionMeta],
    *,
    frame: int | None = None,
) -> RegionFix | None:
    """Resolve a coordinate to a single primary region.

    Overworld matches are preferred unless ``frame`` pins a sub-map. Use
    :func:`resolve_matches` when the caller needs every overlapping candidate.
    """
    matches = resolve_matches(coord, regions, frame=frame)
    return matches[0] if matches else None


def resolve_text(text: str, maps_dir: str | Path) -> RegionFix | None:
    """Convenience: OCR text -> region fix (or None if unparseable/off-map)."""
    coord = parse_coordinate_text(text)
    if coord is None:
        return None
    return resolve_overworld_fix(coord, load_overworld_regions(maps_dir))
