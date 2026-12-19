"""Small geometry value objects shared by capture, calibration, and CV code.

All coordinates are expressed as integers in capture-pixel space unless the
name explicitly says "ratio". Region origins are the top-left corner.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class GeometryError(ValueError):
    """Raised when a geometry value is invalid or out of bounds."""


@dataclass(frozen=True)
class Size:
    """Width/height pair, always positive."""

    width: int
    height: int

    def __post_init__(self) -> None:
        for field_name in ("width", "height"):
            value = getattr(self, field_name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise GeometryError(f"{field_name} must be an int, got {value!r}")
            if value <= 0:
                raise GeometryError(f"{field_name} must be positive, got {value}")

    @property
    def area(self) -> int:
        return self.width * self.height

    def to_dict(self) -> dict[str, int]:
        return {"width": self.width, "height": self.height}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Size:
        try:
            return cls(width=int(data["width"]), height=int(data["height"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise GeometryError(f"invalid size payload: {data!r}") from exc


@dataclass(frozen=True)
class Region:
    """Integer rectangle in capture-pixel space."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        for field_name in ("x", "y", "width", "height"):
            value = getattr(self, field_name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise GeometryError(f"{field_name} must be an int, got {value!r}")
        if self.x < 0 or self.y < 0:
            raise GeometryError(f"region origin must be non-negative, got ({self.x}, {self.y})")
        if self.width <= 0 or self.height <= 0:
            raise GeometryError(
                f"region size must be positive, got {self.width}x{self.height}"
            )

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.width // 2, self.y + self.height // 2

    @property
    def size(self) -> Size:
        return Size(self.width, self.height)

    def contains(self, other: Region) -> bool:
        return (
            other.x >= self.x
            and other.y >= self.y
            and other.right <= self.right
            and other.bottom <= self.bottom
        )

    def to_grim_geometry(self) -> str:
        """Geometry string accepted by ``grim -g`` (``x,y wxh``)."""
        return f"{self.x},{self.y} {self.width}x{self.height}"

    def to_mss_monitor(self) -> dict[str, int]:
        return {"left": self.x, "top": self.y, "width": self.width, "height": self.height}

    def to_bettercam_box(self) -> tuple[int, int, int, int]:
        """BetterCam/DXCam use inclusive ``(left, top, right, bottom)`` boxes."""
        return self.x, self.y, self.right - 1, self.bottom - 1

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Region:
        try:
            return cls(
                x=int(data["x"]),
                y=int(data["y"]),
                width=int(data["width"]),
                height=int(data["height"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise GeometryError(f"invalid region payload: {data!r}") from exc


@dataclass(frozen=True)
class RegionRatio:
    """Region expressed as fractions of a screen size (0.0 - 1.0)."""

    x: float
    y: float
    width: float
    height: float

    _EPSILON = 1e-6

    def __post_init__(self) -> None:
        values = (self.x, self.y, self.width, self.height)
        if not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values):
            raise GeometryError(f"ratio values must be numbers, got {values!r}")
        if self.width <= 0 or self.height <= 0:
            raise GeometryError("ratio width/height must be positive")
        if self.x < 0 or self.y < 0:
            raise GeometryError("ratio origin must be non-negative")
        if self.x + self.width > 1 + self._EPSILON or self.y + self.height > 1 + self._EPSILON:
            raise GeometryError("ratio region must fit inside the screen (0.0 - 1.0)")

    @classmethod
    def from_region(cls, region: Region, screen: Size) -> RegionRatio:
        ensure_inside(region, screen)
        return cls(
            x=region.x / screen.width,
            y=region.y / screen.height,
            width=region.width / screen.width,
            height=region.height / screen.height,
        )

    def to_region(self, screen: Size) -> Region:
        x = int(round(self.x * screen.width))
        y = int(round(self.y * screen.height))
        width = int(round(self.width * screen.width))
        height = int(round(self.height * screen.height))
        # Rounding must never push the derived region outside the screen.
        width = max(1, min(width, screen.width - x))
        height = max(1, min(height, screen.height - y))
        return Region(x=x, y=y, width=width, height=height)

    def to_dict(self) -> dict[str, float]:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RegionRatio:
        try:
            return cls(
                x=float(data["x"]),
                y=float(data["y"]),
                width=float(data["width"]),
                height=float(data["height"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise GeometryError(f"invalid region ratio payload: {data!r}") from exc


def ensure_inside(region: Region, screen: Size) -> Region:
    """Validate that ``region`` fits inside ``screen`` and return it."""
    if region.right > screen.width or region.bottom > screen.height:
        raise GeometryError(
            f"region {region.to_dict()} exceeds screen {screen.width}x{screen.height}"
        )
    return region


#: Standard game aspect ratios a borderless window may letterbox/pillarbox to.
PILLARBOX_ASPECTS: tuple[float, ...] = (16 / 9, 16 / 10, 4 / 3)


def pillarbox_offsets(width: int, height: int) -> tuple[int, ...]:
    """Left offsets where a narrower game image could sit inside a wider screen.

    An ultrawide monitor running the game borderless either fills the screen
    (HUD at x=0) or centers a 16:9/16:10/4:3 image, pushing the bottom-left
    HUD readout right by the width of the black bar. These are the only
    horizontal positions the readout can occupy in the pillarboxed case.
    """
    if width <= 0 or height <= 0:
        return ()
    if width / height <= PILLARBOX_ASPECTS[0] + 0.01:
        return ()
    offsets: list[int] = []
    for aspect in PILLARBOX_ASPECTS:
        content_w = int(round(height * aspect))
        if content_w < width:
            left = (width - content_w) // 2
            if left > 0 and left not in offsets:
                offsets.append(left)
    return tuple(offsets)


def parse_region(value: str) -> Region:
    """Parse ``"x,y,w,h"`` or ``"x,y wxh"`` (grim style) into a Region."""
    text = value.strip().replace("x", ",").replace(" ", ",")
    parts = [part for part in text.split(",") if part != ""]
    if len(parts) != 4:
        raise GeometryError(f"expected 'x,y,w,h' or 'x,y wxh', got {value!r}")
    try:
        x, y, width, height = (int(part) for part in parts)
    except ValueError as exc:
        raise GeometryError(f"region values must be integers, got {value!r}") from exc
    return Region(x=x, y=y, width=width, height=height)
