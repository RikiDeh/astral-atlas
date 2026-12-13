"""Calibration helpers: interactive ROI selection and two-point scale math.

The two-point fallback (PRD FR-5b) lets the user mark the same two landmarks
on the minimap crop and on the world map. The ratio of the two distances is
``scale_ratio`` (1 minimap px = N world-map px); the offset maps minimap ROI
coordinates into world-map pixels.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from .geometry import Region

Point = tuple[float, float]


class CalibrationToolError(RuntimeError):
    """Raised for unusable images, cancelled GUI sessions, or bad landmarks."""


@dataclass(frozen=True)
class ScaleCalibration:
    scale: float
    offset_x: float
    offset_y: float

    def __post_init__(self) -> None:
        if not (self.scale > 0 and math.isfinite(self.scale)):
            raise CalibrationToolError(f"scale must be positive, got {self.scale!r}")

    @property
    def offset(self) -> Point:
        return self.offset_x, self.offset_y

    def map_point(self, minimap_point: Point) -> Point:
        """Map a point in minimap-ROI pixels to world-map pixels."""
        return (
            self.offset_x + self.scale * minimap_point[0],
            self.offset_y + self.scale * minimap_point[1],
        )

    def to_dict(self) -> dict[str, float]:
        return {"scale": self.scale, "offset_x": self.offset_x, "offset_y": self.offset_y}


def _as_point(value: Sequence[float], label: str) -> Point:
    if len(value) != 2:
        raise CalibrationToolError(f"{label} must be an (x, y) pair, got {value!r}")
    x, y = float(value[0]), float(value[1])
    if not (math.isfinite(x) and math.isfinite(y)):
        raise CalibrationToolError(f"{label} contains non-finite values: {value!r}")
    return x, y


def _distance(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def compute_scale_from_points(
    minimap_a: Sequence[float],
    minimap_b: Sequence[float],
    map_a: Sequence[float],
    map_b: Sequence[float],
) -> ScaleCalibration:
    """Compute scale + offset from two corresponding landmark pairs."""
    mini_a = _as_point(minimap_a, "minimap_a")
    mini_b = _as_point(minimap_b, "minimap_b")
    world_a = _as_point(map_a, "map_a")
    world_b = _as_point(map_b, "map_b")

    minimap_distance = _distance(mini_a, mini_b)
    map_distance = _distance(world_a, world_b)
    if minimap_distance < 1e-6:
        raise CalibrationToolError("the two minimap landmarks are identical")
    if map_distance < 1e-6:
        raise CalibrationToolError("the two world-map landmarks are identical")

    scale = map_distance / minimap_distance
    offset_x = world_a[0] - scale * mini_a[0]
    offset_y = world_a[1] - scale * mini_a[1]
    return ScaleCalibration(scale=scale, offset_x=offset_x, offset_y=offset_y)


def fit_for_display(
    image: np.ndarray,
    max_width: int = 1600,
    max_height: int = 900,
) -> tuple[np.ndarray, float]:
    """Downscale large images for the GUI. Returns (display, factor)."""
    if image.size == 0:
        raise CalibrationToolError("cannot display an empty image")
    height, width = image.shape[:2]
    factor = min(1.0, max_width / width, max_height / height)
    if factor >= 1.0:
        return image, 1.0
    display = cv2.resize(
        image,
        (max(1, int(round(width * factor))), max(1, int(round(height * factor)))),
        interpolation=cv2.INTER_AREA,
    )
    return display, factor


def _to_source(point: Point, factor: float) -> Point:
    return point[0] / factor, point[1] / factor


def gui_available() -> bool:
    import os

    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        cv2.namedWindow("__wuwa_gui_probe__", cv2.WINDOW_NORMAL)
        cv2.destroyWindow("__wuwa_gui_probe__")
        cv2.waitKey(1)
        return True
    except cv2.error:
        return False


def select_roi_interactive(image: np.ndarray, title: str = "WuWa ROI") -> Region:
    """Let the user drag a rectangle; returns coordinates in source pixels."""
    display, factor = fit_for_display(image)
    try:
        cv2.namedWindow(title, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(title, display.shape[1], display.shape[0])
        x, y, width, height = cv2.selectROI(
            title, display, showCrosshair=True, fromCenter=False
        )
    except cv2.error as exc:
        raise CalibrationToolError(
            "OpenCV GUI is unavailable; pass --roi 'x,y,w,h' instead"
        ) from exc
    finally:
        try:
            cv2.destroyWindow(title)
            cv2.waitKey(1)
        except cv2.error:
            pass
    if width <= 0 or height <= 0:
        raise CalibrationToolError("ROI selection was cancelled or empty")
    x, y = _to_source((x, y), factor)
    width, height = width / factor, height / factor
    return Region(
        x=int(round(x)),
        y=int(round(y)),
        width=int(round(width)),
        height=int(round(height)),
    )


def _draw_marker(image: np.ndarray, point: Point, label: str) -> None:
    center = (int(round(point[0])), int(round(point[1])))
    cv2.circle(image, center, 7, (0, 255, 255), -1)
    cv2.circle(image, center, 9, (0, 0, 0), 2)
    cv2.putText(
        image,
        label,
        (center[0] + 12, center[1] - 10),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        (0, 255, 255),
        2,
        cv2.LINE_AA,
    )


def pick_points_interactive(
    image: np.ndarray,
    count: int = 2,
    title: str = "Pick points",
) -> list[Point]:
    """Collect ``count`` left clicks, returning coordinates in source pixels."""
    if count <= 0:
        raise CalibrationToolError("count must be positive")
    display, factor = fit_for_display(image)
    points: list[Point] = []
    window = title

    def on_mouse(event: int, x: int, y: int, flags: int, param: object) -> None:
        if event != cv2.EVENT_LBUTTONDOWN or len(points) >= count:
            return
        source_point = _to_source((x, y), factor)
        points.append(source_point)
        _draw_marker(display, (x, y), str(len(points)))
        cv2.imshow(window, display)

    try:
        cv2.namedWindow(window, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(window, display.shape[1], display.shape[0])
        cv2.setMouseCallback(window, on_mouse)
        cv2.imshow(window, display)
        while len(points) < count:
            key = cv2.waitKey(20) & 0xFF
            if key in (27, ord("q")):
                raise CalibrationToolError("point selection cancelled")
            if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                raise CalibrationToolError("point selection window was closed")
    except cv2.error as exc:
        raise CalibrationToolError(
            "OpenCV GUI is unavailable; pass the point coordinates as CLI arguments"
        ) from exc
    finally:
        try:
            cv2.destroyWindow(window)
            cv2.waitKey(1)
        except cv2.error:
            pass
    if len(points) != count:
        raise CalibrationToolError(f"expected {count} points, got {len(points)}")
    return points
