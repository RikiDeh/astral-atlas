"""Masking helpers for the minimap template.

The minimap center shows the character arrow and the outer ring shows the
compass frame. Both would hurt matching, so the shared template is a donut
(PRD FR-3). Radii are in *native* ROI pixels and are rescaled with the
template.
"""

from __future__ import annotations

import numpy as np


class MaskError(ValueError):
    """Raised for invalid mask geometry."""


def donut_mask(
    shape: tuple[int, int],
    inner_radius: float,
    outer_radius: float,
    center: tuple[float, float] | None = None,
) -> np.ndarray:
    """Return an 8-bit 0/255 mask keeping only ``inner <= r <= outer``."""
    if len(shape) != 2:
        raise MaskError(f"mask shape must be (height, width), got {shape!r}")
    height, width = int(shape[0]), int(shape[1])
    if height <= 0 or width <= 0:
        raise MaskError(f"mask shape must be positive, got {shape!r}")
    if not 0 <= inner_radius < outer_radius:
        raise MaskError(
            f"radii must satisfy 0 <= inner < outer, got {inner_radius}..{outer_radius}"
        )
    if center is None:
        center_x, center_y = width // 2, height // 2
    else:
        center_x, center_y = float(center[0]), float(center[1])

    ys, xs = np.ogrid[:height, :width]
    radius = np.sqrt((xs - center_x) ** 2 + (ys - center_y) ** 2)
    inside = (radius >= inner_radius) & (radius <= outer_radius)
    return (inside.astype(np.uint8)) * 255
