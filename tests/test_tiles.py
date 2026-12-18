from __future__ import annotations

import json

import numpy as np
import pytest
from PIL import Image

from tracker.tiles import TileError, build_tile_pyramid


def gradient_image(width: int = 300, height: int = 180) -> Image.Image:
    x = np.linspace(0, 255, width, dtype=np.uint8)
    y = np.linspace(0, 255, height, dtype=np.uint8)
    red = np.tile(x, (height, 1))
    green = np.tile(y[:, None], (1, width))
    blue = np.full((height, width), 128, dtype=np.uint8)
    rgb = np.dstack([red, green, blue])
    return Image.fromarray(rgb, mode="RGB").convert("RGBA")


def test_build_tile_pyramid_levels_and_manifest(tmp_path) -> None:
    pyramid = build_tile_pyramid(
        gradient_image(), tmp_path, tile_size=128, max_zoom=2
    )

    assert pyramid.width == 300
    assert pyramid.height == 180
    assert pyramid.min_zoom == 0
    assert pyramid.max_zoom == 2
    # z2: 3x2, z1: 2x1, z0: 1x1
    assert pyramid.tile_count == 9
    assert (tmp_path / "2" / "0" / "0.png").is_file()
    assert (tmp_path / "2" / "2" / "1.png").is_file()
    assert (tmp_path / "0" / "0" / "0.png").is_file()

    manifest = json.loads((tmp_path / "tiles.json").read_text(encoding="utf-8"))
    assert manifest["bounds"] == [[-180, 0], [0, 300]]
    assert manifest["scheme"] == "xyz"
    assert manifest["tile_count"] == 9

    edge = Image.open(tmp_path / "2" / "2" / "1.png")
    assert edge.size == (128, 128)  # padded edge tile
    assert edge.mode == "RGBA"


def test_transparent_tiles_are_skipped(tmp_path) -> None:
    transparent = Image.new("RGBA", (300, 180), (0, 0, 0, 0))
    pyramid = build_tile_pyramid(transparent, tmp_path, tile_size=128, max_zoom=2)
    assert pyramid.tile_count == 0
    assert not list(tmp_path.glob("**/*.png"))
    assert (tmp_path / "tiles.json").is_file()


def test_default_max_zoom_keeps_native_detail(tmp_path) -> None:
    pyramid = build_tile_pyramid(gradient_image(600, 400), tmp_path, tile_size=256)
    assert pyramid.max_zoom == 2
    # Native 600x400 at z2 -> 3x2 tiles; lower levels add more.
    assert pyramid.tile_count >= 6
    assert (tmp_path / "2" / "0" / "0.png").is_file()


def test_manifest_path_override(tmp_path) -> None:
    manifest = tmp_path / "meta" / "map.json"
    build_tile_pyramid(
        gradient_image(100, 100),
        tmp_path / "tiles",
        tile_size=64,
        max_zoom=0,
        manifest_path=manifest,
    )
    assert manifest.is_file()
    assert not (tmp_path / "tiles" / "tiles.json").exists()


def test_webp_tiles_keep_size_and_alpha(tmp_path) -> None:
    source = gradient_image().copy()
    source.putalpha(128)  # semi-transparent, like the appsample chart margins
    pyramid = build_tile_pyramid(
        source, tmp_path, tile_size=128, max_zoom=1, image_format="webp"
    )
    assert pyramid.tile_count == 8
    assert not list(tmp_path.glob("**/*.png"))
    tile = Image.open(tmp_path / "1" / "0" / "0.webp")
    assert tile.size == (128, 128)
    assert tile.mode == "RGBA"
    assert tile.getchannel("A").getextrema()[0] < 255


def test_invalid_inputs(tmp_path) -> None:
    with pytest.raises(TileError):
        build_tile_pyramid(tmp_path / "missing.png", tmp_path / "out")
    with pytest.raises(TileError, match="tile_size"):
        build_tile_pyramid(gradient_image(10, 10), tmp_path / "out", tile_size=0)
    with pytest.raises(TileError, match="max_zoom"):
        build_tile_pyramid(gradient_image(10, 10), tmp_path / "out", max_zoom=99)
    with pytest.raises(TileError, match="format"):
        build_tile_pyramid(gradient_image(10, 10), tmp_path / "out", image_format="gif")
