from __future__ import annotations

import numpy as np
import pytest

from tracker.imageio import ImageIOError, read_image, write_image
from tracker.preprocess import PreprocessParams, preprocess, save_preprocessed_map


def sample_image() -> np.ndarray:
    x = np.linspace(0, 255, 64, dtype=np.uint8)
    y = np.linspace(0, 255, 48, dtype=np.uint8)
    blue = np.tile(x, (48, 1))
    green = np.tile(y[:, None], (1, 64))
    red = np.full((48, 64), 100, dtype=np.uint8)
    return np.dstack([blue, green, red])


def test_preprocess_modes() -> None:
    image = sample_image()
    gray = preprocess(image, "gray")
    assert gray.shape == (48, 64)
    assert gray.dtype == np.uint8

    clahe = preprocess(image, "clahe")
    assert clahe.shape == gray.shape
    assert clahe.dtype == np.uint8
    assert not np.array_equal(clahe, gray)

    edges = preprocess(image, "edge")
    assert edges.shape == gray.shape
    assert set(np.unique(edges)).issubset({0, 255})

    with pytest.raises(ValueError, match="unknown preprocessing mode"):
        preprocess(image, "magic")


def test_preprocess_accepts_gray_bgra_and_float() -> None:
    gray = sample_image()[:, :, 1]
    assert preprocess(gray, "gray").shape == (48, 64)

    bgra = np.dstack([sample_image(), np.full((48, 64), 255, dtype=np.uint8)])
    assert preprocess(bgra, "clahe").shape == (48, 64)

    floats = sample_image().astype(np.float32) / 255.0
    converted = preprocess(floats, "gray")
    assert converted.dtype == np.uint8

    with pytest.raises(ValueError, match="expected"):
        preprocess(np.zeros((4, 4, 2), dtype=np.uint8), "gray")


def test_preprocess_params_validation() -> None:
    with pytest.raises(ValueError):
        PreprocessParams(clahe_clip_limit=0)
    with pytest.raises(ValueError):
        PreprocessParams(canny_low=200, canny_high=100)


def test_save_preprocessed_map_outputs(tmp_path) -> None:
    source = tmp_path / "map with spaces.png"
    write_image(source, sample_image())

    outputs = save_preprocessed_map(
        source,
        tmp_path / "cv",
        modes=("gray", "clahe", "edge"),
        global_downscale=0.5,
    )

    assert set(outputs) == {"gray", "clahe", "edge", "gray_global", "clahe_global"}
    for path in outputs.values():
        assert path.is_file()
    global_gray = read_image(outputs["gray_global"], flags=0)
    assert global_gray.shape == (24, 32)

    with pytest.raises(ValueError, match="global_downscale"):
        save_preprocessed_map(source, tmp_path / "cv", modes=("gray",), global_downscale=2)


def test_read_write_unicode_paths(tmp_path) -> None:
    path = tmp_path / "peta 地图 ünïcode.png"
    image = sample_image()
    write_image(path, image)
    loaded = read_image(path)
    assert loaded.shape == image.shape

    with pytest.raises(ImageIOError):
        read_image(tmp_path / "missing.png")
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    with pytest.raises(ImageIOError, match="empty"):
        read_image(empty)
