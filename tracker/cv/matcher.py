"""Two-stage masked template matching against the world map.

Why not ORB? On the real Phase 0 assets ORB produced 8-15 good matches but a
wrong affine estimate (~460,1084 instead of 1024,750). Masked
``TM_CCOEFF_NORMED`` template matching is the measured reliable method, so the
global stage uses a coarse-to-fine template sweep at the *fixed* calibration
scale, and the local stage searches a small window around the last position.

Minimap and map go through the same CLAHE pipeline (PRD FR-3a); only the
minimap template is masked as a donut (FR-3).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from ..geometry import Region, Size
from ..preprocess import PreprocessParams, preprocess
from .masking import donut_mask

MATCH_METHOD = cv2.TM_CCOEFF_NORMED


class MatchingError(RuntimeError):
    """Raised when the map/template geometry cannot be matched."""


@dataclass(frozen=True)
class MatchResult:
    """Best match centre in world-map pixel coordinates."""

    x: float
    y: float
    confidence: float
    scale: float
    stage: str
    template_width: int
    template_height: int

    @property
    def center(self) -> tuple[float, float]:
        return self.x, self.y

    def to_dict(self) -> dict[str, float | int | str]:
        return {
            "x": round(self.x, 2),
            "y": round(self.y, 2),
            "confidence": round(self.confidence, 4),
            "scale": self.scale,
            "stage": self.stage,
            "template_width": self.template_width,
            "template_height": self.template_height,
        }


@dataclass(frozen=True)
class PreparedTemplate:
    """A minimap crop preprocessed and resized to world-map scale."""

    image: np.ndarray
    mask: np.ndarray
    scale: float
    native_size: Size

    @property
    def width(self) -> int:
        return int(self.image.shape[1])

    @property
    def height(self) -> int:
        return int(self.image.shape[0])


class MapMatcher:
    """Masked multi-stage matcher with a cached, preprocessed world map."""

    def __init__(
        self,
        map_image: np.ndarray,
        scale_ratio: float,
        mask_inner_radius: float = 26,
        mask_outer_radius: float = 86,
        coarse_factor: float = 0.5,
        refine_radius: int = 16,
        preprocess_params: PreprocessParams | None = None,
    ) -> None:
        if not isinstance(map_image, np.ndarray) or map_image.size == 0:
            raise MatchingError("map image must be a non-empty numpy array")
        if not scale_ratio > 0 or not math.isfinite(scale_ratio):
            raise MatchingError(f"scale_ratio must be positive, got {scale_ratio!r}")
        if not 0 < coarse_factor <= 1:
            raise MatchingError("coarse_factor must be in (0, 1]")
        if refine_radius < 0:
            raise MatchingError("refine_radius must be non-negative")

        self.params = preprocess_params or PreprocessParams()
        self.map_gray = preprocess(map_image, mode="clahe", params=self.params)
        self.height, self.width = self.map_gray.shape[:2]
        self.scale_ratio = float(scale_ratio)
        self.mask_inner_radius = float(mask_inner_radius)
        self.mask_outer_radius = float(mask_outer_radius)
        self.coarse_factor = float(coarse_factor)
        self.refine_radius = int(refine_radius)
        self._coarse_maps: dict[float, np.ndarray] = {}

    @property
    def map_size(self) -> Size:
        return Size(self.width, self.height)

    def prepare_template(self, minimap_image: np.ndarray) -> PreparedTemplate:
        """Preprocess a minimap crop and scale it with the fixed ratio."""
        if not isinstance(minimap_image, np.ndarray) or minimap_image.size == 0:
            raise MatchingError("minimap image must be a non-empty numpy array")
        processed = preprocess(minimap_image, mode="clahe", params=self.params)
        native_height, native_width = processed.shape[:2]
        mask = donut_mask(
            (native_height, native_width),
            self.mask_inner_radius,
            self.mask_outer_radius,
        )

        scaled_width = max(1, int(round(native_width * self.scale_ratio)))
        scaled_height = max(1, int(round(native_height * self.scale_ratio)))
        if scaled_width > self.width or scaled_height > self.height:
            raise MatchingError(
                f"scaled template {scaled_width}x{scaled_height} is larger than map "
                f"{self.width}x{self.height}; check scale_ratio"
            )
        if (scaled_width, scaled_height) != (native_width, native_height):
            image = cv2.resize(
                processed, (scaled_width, scaled_height), interpolation=cv2.INTER_LINEAR
            )
            mask = cv2.resize(
                mask, (scaled_width, scaled_height), interpolation=cv2.INTER_NEAREST
            )
        else:
            image = processed
        return PreparedTemplate(
            image=image,
            mask=mask,
            scale=self.scale_ratio,
            native_size=Size(native_width, native_height),
        )

    def _coarse_map(self, factor: float) -> np.ndarray:
        if factor not in self._coarse_maps:
            self._coarse_maps[factor] = cv2.resize(
                self.map_gray,
                None,
                fx=factor,
                fy=factor,
                interpolation=cv2.INTER_AREA,
            )
        return self._coarse_maps[factor]

    def _match_arrays(
        self,
        search_image: np.ndarray,
        template_image: np.ndarray,
        template_mask: np.ndarray | None,
        origin: tuple[int, int] = (0, 0),
    ) -> tuple[float, tuple[float, float]]:
        template_height, template_width = template_image.shape[:2]
        search_height, search_width = search_image.shape[:2]
        if search_width < template_width or search_height < template_height:
            raise MatchingError(
                f"search window {search_width}x{search_height} is smaller than template "
                f"{template_width}x{template_height}"
            )
        if template_mask is None:
            result = cv2.matchTemplate(search_image, template_image, MATCH_METHOD)
        else:
            result = cv2.matchTemplate(
                search_image, template_image, MATCH_METHOD, mask=template_mask
            )
        _, max_value, _, max_location = cv2.minMaxLoc(result)
        confidence = float(max_value) if math.isfinite(max_value) else 0.0
        center_x = origin[0] + max_location[0] + template_width / 2.0
        center_y = origin[1] + max_location[1] + template_height / 2.0
        return confidence, (center_x, center_y)

    def _search_region(
        self,
        center: tuple[float, float],
        template_width: int,
        template_height: int,
        radius: float,
    ) -> Region:
        """Window where the template centre may lie within ``radius``."""
        if not math.isfinite(center[0]) or not math.isfinite(center[1]):
            raise MatchingError(f"invalid search centre {center!r}")
        max_x0 = self.width - template_width
        max_y0 = self.height - template_height
        if max_x0 < 0 or max_y0 < 0:
            raise MatchingError("template is larger than the map")
        half_width = template_width / 2.0 + radius
        half_height = template_height / 2.0 + radius
        x0 = min(max(0, int(math.floor(center[0] - half_width))), max_x0)
        y0 = min(max(0, int(math.floor(center[1] - half_height))), max_y0)
        x1 = max(template_width, min(self.width, int(math.ceil(center[0] + half_width))))
        y1 = max(template_height, min(self.height, int(math.ceil(center[1] + half_height))))
        return Region(x=x0, y=y0, width=x1 - x0, height=y1 - y0)

    def _match_in_region(
        self,
        search_image: np.ndarray,
        prepared: PreparedTemplate,
        region: Region | None,
    ) -> tuple[float, tuple[float, float]]:
        if region is None:
            return self._match_arrays(search_image, prepared.image, prepared.mask)
        search_height, search_width = search_image.shape[:2]
        if (
            region.right > search_width
            or region.bottom > search_height
            or region.width < prepared.width
            or region.height < prepared.height
        ):
            raise MatchingError(
                f"search region {region.to_dict()} is not usable for template "
                f"{prepared.width}x{prepared.height} on {search_width}x{search_height}"
            )
        crop = search_image[region.y : region.bottom, region.x : region.right]
        return self._match_arrays(
            crop, prepared.image, prepared.mask, origin=(region.x, region.y)
        )

    def _result(
        self,
        confidence: float,
        center: tuple[float, float],
        prepared: PreparedTemplate,
        stage: str,
    ) -> MatchResult:
        return MatchResult(
            x=float(center[0]),
            y=float(center[1]),
            confidence=float(confidence),
            scale=prepared.scale,
            stage=stage,
            template_width=prepared.width,
            template_height=prepared.height,
        )

    def global_search(self, minimap_image: np.ndarray) -> MatchResult:
        """Find the character anywhere on the map using coarse-to-fine search."""
        prepared = self.prepare_template(minimap_image)
        factor = self.coarse_factor

        if factor < 1:
            coarse_map = self._coarse_map(factor)
            coarse_width = max(1, int(round(prepared.width * factor)))
            coarse_height = max(1, int(round(prepared.height * factor)))
            if coarse_width <= coarse_map.shape[1] and coarse_height <= coarse_map.shape[0]:
                coarse_image = cv2.resize(
                    prepared.image, (coarse_width, coarse_height), interpolation=cv2.INTER_AREA
                )
                coarse_mask = cv2.resize(
                    prepared.mask, (coarse_width, coarse_height), interpolation=cv2.INTER_NEAREST
                )
                _, (coarse_x, coarse_y) = self._match_arrays(
                    coarse_map, coarse_image, coarse_mask
                )
                coarse_center = (coarse_x / factor, coarse_y / factor)
                region = self._search_region(
                    coarse_center, prepared.width, prepared.height, self.refine_radius
                )
                confidence, center = self._match_in_region(self.map_gray, prepared, region)
                return self._result(confidence, center, prepared, "global")

        confidence, center = self._match_in_region(self.map_gray, prepared, None)
        return self._result(confidence, center, prepared, "global")

    def local_track(
        self,
        minimap_image: np.ndarray,
        last_center: tuple[float, float],
        radius: int | float,
    ) -> MatchResult:
        """Match in a bounded window around the last known map position."""
        if radius < 0:
            raise MatchingError("local search radius must be non-negative")
        last_x, last_y = last_center
        if not (0 <= last_x <= self.width and 0 <= last_y <= self.height):
            raise MatchingError(
                f"last centre {last_center!r} is outside map {self.width}x{self.height}"
            )
        prepared = self.prepare_template(minimap_image)
        region = self._search_region(
            last_center, prepared.width, prepared.height, float(radius)
        )
        confidence, center = self._match_in_region(self.map_gray, prepared, region)
        return self._result(confidence, center, prepared, "local")
