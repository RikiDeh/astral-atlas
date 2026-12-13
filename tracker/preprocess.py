"""Shared preprocessing pipeline for minimap crops and world-map assets.

PRD FR-3a requires the *exact same* preprocessing for both sides of the
matcher. Import :func:`preprocess` from here in the Phase 3 CV engine instead
of re-implementing grayscale/CLAHE/edge handling.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .imageio import read_image, write_image

MODES = ("gray", "clahe", "edge")


@dataclass(frozen=True)
class PreprocessParams:
    clahe_clip_limit: float = 2.0
    clahe_tile_grid: int = 8
    canny_low: int = 50
    canny_high: int = 150

    def __post_init__(self) -> None:
        if self.clahe_clip_limit <= 0:
            raise ValueError("clahe_clip_limit must be positive")
        if self.clahe_tile_grid <= 0:
            raise ValueError("clahe_tile_grid must be positive")
        if not 0 <= self.canny_low < self.canny_high <= 255:
            raise ValueError("Canny thresholds must satisfy 0 <= low < high <= 255")


def _to_gray(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        gray = image
    elif image.ndim == 3 and image.shape[2] in (3, 4):
        code = cv2.COLOR_BGR2GRAY if image.shape[2] == 3 else cv2.COLOR_BGRA2GRAY
        gray = cv2.cvtColor(image, code)
    else:
        raise ValueError(f"expected a grayscale or BGR/BGRA image, got shape {image.shape}")
    if gray.dtype != np.uint8:
        if np.issubdtype(gray.dtype, np.floating):
            gray = np.clip(gray * 255.0, 0, 255).astype(np.uint8)
        else:
            gray = np.clip(gray, 0, 255).astype(np.uint8)
    return gray


def _clahe(gray: np.ndarray, params: PreprocessParams) -> np.ndarray:
    clahe = cv2.createCLAHE(
        clipLimit=params.clahe_clip_limit,
        tileGridSize=(params.clahe_tile_grid, params.clahe_tile_grid),
    )
    return clahe.apply(gray)


def preprocess(
    image: np.ndarray,
    mode: str = "clahe",
    params: PreprocessParams | None = None,
) -> np.ndarray:
    """Run the shared grayscale/CLAHE/edge pipeline.

    Args:
        image: BGR, BGRA, or grayscale array.
        mode: ``gray``, ``clahe``, or ``edge`` (CLAHE followed by Canny).
        params: tuning values; defaults are the Phase 0 starting point.
    """
    if mode not in MODES:
        raise ValueError(f"unknown preprocessing mode {mode!r}; choose from {MODES}")
    params = params or PreprocessParams()
    gray = _to_gray(image)
    if mode == "gray":
        return gray
    enhanced = _clahe(gray, params)
    if mode == "clahe":
        return enhanced
    return cv2.Canny(enhanced, params.canny_low, params.canny_high)


def save_preprocessed_map(
    image_path: str | Path,
    out_dir: str | Path,
    modes: tuple[str, ...] = ("gray", "clahe", "edge"),
    params: PreprocessParams | None = None,
    global_downscale: float | None = 0.5,
) -> dict[str, Path]:
    """Generate CV-ready variants of a user-supplied world map.

    ``*_global.png`` variants are downscaled for the ORB global search stage;
    the full-resolution ``*_<mode>.png`` files are used for local matching.
    Returns a mapping of variant key -> written path.
    """
    params = params or PreprocessParams()
    source = read_image(image_path)
    stem = Path(image_path).stem
    out_dir = Path(out_dir)
    outputs: dict[str, Path] = {}

    for mode in modes:
        processed = preprocess(source, mode=mode, params=params)
        full_path = out_dir / f"{stem}_{mode}.png"
        write_image(full_path, processed)
        outputs[mode] = full_path

        if global_downscale is not None and mode != "edge":
            if not 0 < global_downscale <= 1:
                raise ValueError("global_downscale must be in (0, 1]")
            small = cv2.resize(
                processed,
                None,
                fx=global_downscale,
                fy=global_downscale,
                interpolation=cv2.INTER_AREA,
            )
            small_path = out_dir / f"{stem}_{mode}_global.png"
            write_image(small_path, small)
            outputs[f"{mode}_global"] = small_path

    return outputs
