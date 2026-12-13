"""Unicode-safe image read/write helpers around OpenCV and Pillow."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


class ImageIOError(RuntimeError):
    """Raised when an image cannot be read or written."""


def read_image(path: str | Path, flags: int = cv2.IMREAD_COLOR) -> np.ndarray:
    """Read an image; works with non-ASCII paths (unlike plain ``cv2.imread``)."""
    path = Path(path)
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError as exc:
        raise ImageIOError(f"cannot read image {path}: {exc}") from exc
    if data.size == 0:
        raise ImageIOError(f"image file is empty: {path}")
    image = cv2.imdecode(data, flags)
    if image is None:
        raise ImageIOError(f"unsupported or corrupt image: {path}")
    return image


def write_image(path: str | Path, image: np.ndarray) -> Path:
    """Write an image; works with non-ASCII paths."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower() or ".png"
    ok, encoded = cv2.imencode(suffix, image)
    if not ok:
        raise ImageIOError(f"cannot encode image as {suffix}: {path}")
    try:
        encoded.tofile(str(path))
    except OSError as exc:
        raise ImageIOError(f"cannot write image {path}: {exc}") from exc
    return path
