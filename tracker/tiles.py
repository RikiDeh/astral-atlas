"""Generate a Leaflet-compatible tile pyramid from a user-supplied map image.

Tiles use standard XYZ layout: ``{z}/{x}/{y}.{ext}`` with row 0 at the top and
256x256 tiles (edge tiles padded with transparency). PNG and WebP output are
supported; WebP keeps the same visual quality at roughly a tenth of the bytes,
which matters because a full chart catalog is thousands of tiles. The map is
downscaled for lower zoom levels and is never upscaled, so max zoom keeps
native detail. The accompanying ``tiles.json`` carries the bounds for
``L.CRS.Simple``.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from PIL import Image

Image.MAX_IMAGE_PIXELS = None  # local trusted assets may exceed Pillow's bomb guard


class TileError(RuntimeError):
    """Raised when a map image cannot be turned into tiles."""


@dataclass(frozen=True)
class TilePyramid:
    width: int
    height: int
    tile_size: int
    min_zoom: int
    max_zoom: int
    tile_count: int

    def bounds(self) -> list[list[int]]:
        """Leaflet bounds for ``L.CRS.Simple`` (lat/lng order, y negative)."""
        return [[-self.height, 0], [0, self.width]]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["bounds"] = self.bounds()
        data["scheme"] = "xyz"
        data["note"] = (
            "Use with L.CRS.Simple, tileSize=tile_size, noWrap=true, tms=false; "
            "tile y=0 is the top row."
        )
        return data


def _open_source(source: str | Path | Image.Image) -> Image.Image:
    try:
        if isinstance(source, Image.Image):
            image = source.copy()
        else:
            path = Path(source)
            if not path.is_file():
                raise TileError(f"map image not found: {path}")
            image = Image.open(path)
            image.load()
    except TileError:
        raise
    except OSError as exc:
        raise TileError(f"cannot open map image {source}: {exc}") from exc
    return image.convert("RGBA")


def _tile_is_transparent(tile: Image.Image) -> bool:
    return tile.getchannel("A").getextrema() == (0, 0)


#: Output formats: extension -> (Pillow format, save options).
TILE_FORMATS: dict[str, tuple[str, dict[str, Any]]] = {
    "png": ("PNG", {"optimize": True}),
    "webp": ("WEBP", {"quality": 90, "method": 4}),
}


def _save_tile(
    tile: Image.Image, tile_size: int, path: Path, image_format: str = "png"
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if tile.size != (tile_size, tile_size):
        canvas = Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 0))
        canvas.paste(tile, (0, 0))
        tile = canvas
    pil_format, options = TILE_FORMATS[image_format]
    tile.save(path, format=pil_format, **options)


def build_tile_pyramid(
    source: str | Path | Image.Image,
    out_dir: str | Path,
    tile_size: int = 256,
    max_zoom: int | None = None,
    skip_transparent: bool = True,
    manifest_path: str | Path | None = None,
    image_format: str = "png",
) -> TilePyramid:
    """Build ``{z}/{x}/{y}.{ext}`` tiles and write a manifest."""
    if tile_size <= 0:
        raise TileError("tile_size must be positive")
    if image_format not in TILE_FORMATS:
        raise TileError(
            f"unsupported tile format: {image_format} "
            f"(expected one of {', '.join(sorted(TILE_FORMATS))})"
        )
    image = _open_source(source)
    width, height = image.size
    if width <= 0 or height <= 0:
        raise TileError("map image is empty")

    if max_zoom is None:
        ratio = max(width, height) / tile_size
        max_zoom = max(0, math.ceil(math.log2(ratio))) if ratio > 1 else 0
    if not 0 <= max_zoom <= 20:
        raise TileError(f"max_zoom out of range: {max_zoom}")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tile_count = 0

    for zoom in range(max_zoom, -1, -1):
        factor = 2 ** (max_zoom - zoom)
        level_width = max(1, math.ceil(width / factor))
        level_height = max(1, math.ceil(height / factor))
        if factor == 1 and (level_width, level_height) == image.size:
            level = image
        else:
            level = image.resize((level_width, level_height), Image.LANCZOS)
        columns = math.ceil(level_width / tile_size)
        rows = math.ceil(level_height / tile_size)
        for tile_x in range(columns):
            for tile_y in range(rows):
                box = (
                    tile_x * tile_size,
                    tile_y * tile_size,
                    min((tile_x + 1) * tile_size, level_width),
                    min((tile_y + 1) * tile_size, level_height),
                )
                tile = level.crop(box)
                if skip_transparent and _tile_is_transparent(tile):
                    continue
                _save_tile(
                    tile,
                    tile_size,
                    out_dir / str(zoom) / str(tile_x) / f"{tile_y}.{image_format}",
                    image_format,
                )
                tile_count += 1

    pyramid = TilePyramid(
        width=width,
        height=height,
        tile_size=tile_size,
        min_zoom=0,
        max_zoom=max_zoom,
        tile_count=tile_count,
    )
    manifest = Path(manifest_path) if manifest_path is not None else out_dir / "tiles.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(pyramid.to_dict(), indent=2) + "\n", encoding="utf-8")
    return pyramid
