"""Bridge between the in-game reference-map pixels and real world coordinates.

.. deprecated::
    Superseded by :mod:`tracker.ocr`. The window capture contains the actual
    bottom-left coordinate readout, so ``scripts/run_coord_tracker.py`` reads
    the world coordinates directly and no screenshot-to-world calibration is
    needed. The bridge is kept only for the legacy minimap tracker
    (``scripts/run_tracker.py --bridge``) and may be removed later.

The portal (window) tracker reads the minimap and reports the player position in
the pixels of an in-game reference screenshot (``sample_map_zoom_in.png``). That
map is a different render from the clean Kuro tiles, so to place the dot on the
clean map we calibrate an affine map ``world = M @ (sx, sy, 1)`` once, from
simultaneous (screenshot px, OCR world coord) pairs captured while the game is
focused. After that the window tracker can run off-workspace and still produce
world coordinates -> clean-map region pixels.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

# RANSAC threshold in world units. The game coordinate is centimetre-scale, and
# a screenshot pixel is on the order of hundreds of world units, so a few
# hundred is a generous inlier band.
_RANSAC_THRESHOLD = 300.0


class BridgeError(RuntimeError):
    """Raised when the bridge cannot be fitted or applied."""


@dataclass(frozen=True)
class BridgeTransform:
    matrix: list[list[float]]  # 2x3: world = M · (sx, sy, 1)
    rms: float
    samples: int

    def apply(self, sx: float, sy: float) -> tuple[float, float]:
        m = self.matrix
        wx = m[0][0] * sx + m[0][1] * sy + m[0][2]
        wy = m[1][0] * sx + m[1][1] * sy + m[1][2]
        return wx, wy

    def to_dict(self) -> dict[str, float | list[list[float]] | int]:
        return {"matrix": self.matrix, "rms": self.rms, "samples": self.samples}

    @classmethod
    def from_dict(cls, data: dict) -> BridgeTransform:
        try:
            matrix = [[float(v) for v in row] for row in data["matrix"]]
        except (KeyError, TypeError, ValueError) as exc:
            raise BridgeError(f"invalid bridge matrix: {exc}") from exc
        if len(matrix) != 2 or any(len(row) != 3 for row in matrix):
            raise BridgeError("bridge matrix must be 2x3")
        return cls(
            matrix=matrix,
            rms=float(data.get("rms", 0.0)),
            samples=int(data.get("samples", 0)),
        )


def fit_bridge(
    pairs: list[tuple[tuple[float, float], tuple[float, float]]],
) -> BridgeTransform:
    """Fit ``world = M · (screenshot px)`` from paired samples."""
    if len(pairs) < 4:
        raise BridgeError(f"need at least 4 pairs, got {len(pairs)}")
    src = np.float32([list(screen) for screen, _ in pairs])
    dst = np.float32([list(world) for _, world in pairs])
    matrix, inliers = cv2.estimateAffine2D(
        src, dst, method=cv2.RANSAC, ransacReprojThreshold=_RANSAC_THRESHOLD
    )
    if matrix is None:
        raise BridgeError("affine fit failed (degenerate or collinear samples)")
    inlier_mask = inliers.ravel().astype(bool) if inliers is not None else np.ones(len(pairs), bool)
    projected = cv2.transform(src.reshape(-1, 1, 2), matrix).reshape(-1, 2)
    residual = np.linalg.norm(projected - dst, axis=1)
    rms = float(np.sqrt(np.mean(residual[inlier_mask] ** 2))) if inlier_mask.any() else float("nan")
    if not math.isfinite(rms):
        raise BridgeError("degenerate fit: non-finite residual")
    return BridgeTransform(
        matrix=matrix.tolist(),
        rms=rms,
        samples=int(inlier_mask.sum()),
    )


def save_bridge(bridge: BridgeTransform, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(bridge.to_dict(), indent=2), encoding="utf-8")


def load_bridge(path: str | Path) -> BridgeTransform:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return BridgeTransform.from_dict(data)
