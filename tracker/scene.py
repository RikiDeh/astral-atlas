"""Tell layered scenes apart from the HUD minimap.

The in-game HUD only exposes ``X/Y/Z`` and every scene of a layered area shares
the same world coordinate space (Lahai Roi over Frostlands Surface, for
example), so a coordinate can match several region bounds at once. Coordinates
alone can never pick the right chart: the minimap texture can.

The HUD minimap is a small, north-up crop of the same art the Kuro map tiles
use, drawn under a translucent view cone and a few icons. Hue distribution is
invariant to rotation, scale and the translucent overlay, so this module
compares a histogram of the minimap disc with the histogram of the matching
patch on every candidate region's tiles. The scene with the smallest distance
wins, but only after a clear margin and a few agreeing frames
(:class:`SceneLock`), which keeps the reported scene from flickering while the
player walks through a palette transition.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .coordinates import RegionMeta
from .imageio import ImageIOError, read_image

REFERENCE_SIZE = (1920, 1080)
# Minimap disc on a 1920x1080 frame: the compass ring starts around x=10 and
# ends near x=196, so this box keeps the usable art and drops the ring.
MINIMAP_BOX = (24.0, 22.0, 158.0, 158.0)
MINIMAP_DISC = 0.47
CENTER_HOLE = 0.16

HUE_BINS = 18
NEUTRAL_SATURATION = 45
MIN_VALUE = 40
# Map pixels around the player to compare. The minimap zoom is not exposed by
# the game, so average over a few plausible world footprints.
PATCH_RADII = (120.0, 180.0, 260.0)

TILE_SIZE = 1024
OCEAN_RGB = (4, 38, 52)

CacheKey = tuple[int, int, int]


@dataclass(frozen=True)
class SceneScore:
    """How well the minimap matches one candidate region's art."""

    region: str
    distance: float


@dataclass(frozen=True)
class SceneDecision:
    """Stable scene after hysteresis, or ``None`` while undecided."""

    region: str | None
    margin: float
    scores: tuple[SceneScore, ...]

    @property
    def stable(self) -> bool:
        return self.region is not None


def minimap_box(frame_size: tuple[int, int]) -> tuple[int, int, int] | None:
    """Return ``(x, y, size)`` of the HUD minimap square for a frame size."""
    width, height = frame_size
    if width <= 0 or height <= 0:
        return None
    sx = width / REFERENCE_SIZE[0]
    sy = height / REFERENCE_SIZE[1]
    size = int(round(MINIMAP_BOX[2] * min(sx, sy)))
    x = int(round(MINIMAP_BOX[0] * sx))
    y = int(round(MINIMAP_BOX[1] * sy))
    if size < 24 or x < 0 or y < 0 or x + size > width or y + size > height:
        return None
    return x, y, size


def minimap_crop(frame: np.ndarray) -> np.ndarray | None:
    """Cut the HUD minimap square out of a full game frame."""
    height, width = frame.shape[:2]
    box = minimap_box((width, height))
    if box is None:
        return None
    x, y, size = box
    return frame[y : y + size, x : x + size]


def _disc_mask(size: int) -> np.ndarray:
    mask = np.zeros((size, size), dtype=np.uint8)
    center = size / 2.0
    cv2.circle(
        mask,
        (int(round(center)), int(round(center))),
        max(2, int(round(size * MINIMAP_DISC))),
        1,
        -1,
    )
    cv2.circle(
        mask,
        (int(round(center)), int(round(center))),
        max(1, int(round(size * CENTER_HOLE))),
        0,
        -1,
    )
    return mask.astype(bool)


_MASK_CACHE: dict[int, np.ndarray] = {}


def disc_mask(size: int) -> np.ndarray:
    mask = _MASK_CACHE.get(size)
    if mask is None:
        mask = _disc_mask(size)
        _MASK_CACHE[size] = mask
    return mask


def palette_signature(patch: np.ndarray, mask: np.ndarray) -> np.ndarray | None:
    """Normalised hue histogram plus a neutral bin (ice/snow reads as neutral).

    The final bin collects low-saturation pixels so white terrain is measured
    by how much of it there is instead of by noisy hue values.
    """
    if patch.size == 0:
        return None
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    hue, sat, val = cv2.split(hsv)
    valid = mask & (val >= MIN_VALUE)
    if not valid.any():
        return None
    hue = hue[valid]
    sat = sat[valid]
    neutral = sat < NEUTRAL_SATURATION
    colored = hue[~neutral]
    bins = np.bincount((colored // (180 // HUE_BINS)).clip(0, HUE_BINS - 1), minlength=HUE_BINS)
    histogram = np.concatenate(
        [bins.astype(np.float32), np.array([neutral.sum()], dtype=np.float32)]
    )
    total = float(histogram.sum())
    if total <= 0.0:
        return None
    return histogram / total


def signature_distance(left: np.ndarray, right: np.ndarray) -> float:
    """Total-variation distance between two palette signatures (0..1)."""
    return float(0.5 * np.abs(left - right).sum())


EDGE_BINS = 16
MIN_EDGE_SHARE = 0.02
# Two candidates closer than this in colour distance are re-ranked by edges.
TIE_MARGIN = 0.03
# Weight of the texture shortfall penalty (blank map vs textured minimap).
TEXTURE_PENALTY = 1.0


def edge_signature(patch: np.ndarray, mask: np.ndarray) -> np.ndarray | None:
    """Normalised histogram of gradient magnitudes and orientations.

    Colour alone cannot separate two layered maps with a similar palette
    (Avinoleum and Fabricatorium are both pale stone), while their coastlines,
    paths and cliffs differ. Gradients are scale-invariant after normalisation
    and ignore the minimap's hue overlay.
    """
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY) if patch.ndim == 3 else patch
    if gray.size == 0 or mask.sum() < 16:
        return None
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    magnitude = cv2.magnitude(gx, gy)
    valid = mask & np.isfinite(magnitude)
    if not valid.any():
        return None
    magnitude = magnitude[valid]
    angle = (np.degrees(np.arctan2(gy, gx)) % 180.0)[valid]
    weights = np.clip(magnitude, 0, np.percentile(magnitude, 99) or 1.0)
    histogram = np.histogram(
        angle, bins=EDGE_BINS, range=(0.0, 180.0), weights=weights
    )[0].astype(np.float32)
    total = float(histogram.sum())
    if total <= 0.0:
        return None
    return histogram / total


def edge_share(patch: np.ndarray, mask: np.ndarray) -> float:
    """Fraction of the patch with meaningful texture (0 = flat colour)."""
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY) if patch.ndim == 3 else patch
    if gray.size == 0 or mask.sum() == 0:
        return 0.0
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    magnitude = cv2.magnitude(gx, gy)
    return float((magnitude[mask] > 24.0).mean())


class TileSampler:
    """Crop map patches straight from Kuro's tile cache, with a small LRU."""

    def __init__(
        self,
        tiles_dir: str | Path,
        *,
        scale: int = 2,
        cache_size: int = 64,
    ) -> None:
        self.tiles_dir = Path(tiles_dir)
        self.scale = max(1, int(scale))
        self.cache_size = max(1, int(cache_size))
        self._cache: OrderedDict[CacheKey, np.ndarray | None] = OrderedDict()

    @property
    def available(self) -> bool:
        return self.tiles_dir.is_dir()

    def _tile(self, frame: int, tx: int, ty: int) -> np.ndarray | None:
        key = (frame, tx, ty)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        path = self.tiles_dir / str(frame) / f"{frame}_{tx}_{ty}.png"
        image: np.ndarray | None = None
        if path.is_file():
            try:
                raw = read_image(path, cv2.IMREAD_UNCHANGED)
            except ImageIOError:
                raw = None
            if raw is not None:
                # Downscale once up front: compositing the ocean colour on the
                # 512px tile is ~5x cheaper than on the native 1024px tile and
                # yields exactly the same pixels after INTER_AREA.
                if self.scale > 1:
                    side = max(1, TILE_SIZE // self.scale)
                    if raw.shape[0] != side or raw.shape[1] != side:
                        raw = cv2.resize(raw, (side, side), interpolation=cv2.INTER_AREA)
                if raw.ndim == 3 and raw.shape[2] == 4:
                    alpha = raw[:, :, 3:4].astype(np.float32) / 255.0
                    rgb = raw[:, :, :3].astype(np.float32)
                    ocean = np.array(OCEAN_RGB[::-1], dtype=np.float32)
                    image = (rgb * alpha + ocean * (1.0 - alpha)).astype(np.uint8)
                else:
                    image = raw[:, :, :3]
        self._cache[key] = image
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)
        return image

    def sample(
        self,
        meta: RegionMeta,
        px: float,
        py: float,
        radius: float,
    ) -> tuple[np.ndarray, np.ndarray] | None:
        """Return ``(patch, valid_mask)`` around map pixel ``(px, py)``."""
        scale = self.scale
        half = max(4, int(round(radius / scale)))
        left = int(round(px / scale)) - half
        top = int(round(py / scale)) - half
        side = half * 2
        patch = np.zeros((side, side, 3), dtype=np.uint8)
        valid = np.zeros((side, side), dtype=bool)

        tile_side = max(1, TILE_SIZE // scale)
        tx_min = int(np.floor(left / tile_side))
        tx_max = int(np.floor((left + side - 1) / tile_side))
        ty_min = int(np.floor(top / tile_side))
        ty_max = int(np.floor((top + side - 1) / tile_side))
        for tx in range(tx_min, tx_max + 1):
            for ty in range(ty_min, ty_max + 1):
                image = self._tile(meta.frame, meta.min_x + tx, meta.max_y - ty)
                if image is None:
                    continue
                x0 = max(left, tx * tile_side)
                x1 = min(left + side, (tx + 1) * tile_side)
                y0 = max(top, ty * tile_side)
                y1 = min(top + side, (ty + 1) * tile_side)
                if x1 <= x0 or y1 <= y0:
                    continue
                dst_x = x0 - left
                dst_y = y0 - top
                src_x = x0 - tx * tile_side
                src_y = y0 - ty * tile_side
                width = x1 - x0
                height = y1 - y0
                if src_x + width > image.shape[1] or src_y + height > image.shape[0]:
                    continue
                patch[dst_y : dst_y + height, dst_x : dst_x + width] = image[
                    src_y : src_y + height, src_x : src_x + width
                ]
                valid[dst_y : dst_y + height, dst_x : dst_x + width] = True

        if valid.mean() < 0.35:
            return None
        return patch, valid


class LayeredSceneDetector:
    """Compare a minimap crop against the tiles of every candidate region."""

    def __init__(
        self,
        tiles_dir: str | Path,
        *,
        scale: int = 2,
        radii: tuple[float, ...] = PATCH_RADII,
    ) -> None:
        self.sampler = TileSampler(tiles_dir, scale=scale)
        self.radii = tuple(float(radius) for radius in radii)

    @property
    def available(self) -> bool:
        return self.sampler.available

    def score(
        self,
        minimap: np.ndarray,
        candidates: list[tuple[RegionMeta, float, float]],
    ) -> list[SceneScore]:
        """Rank ``(meta, px, py)`` candidates by how well their art matches.

        Colour (hue distribution) is the primary signal because it survives the
        minimap's rotation, zoom and translucent overlay; it ranked every
        confidently-separated pair correctly in testing. Edge structure is only
        a tie-breaker when two candidates have nearly the same colour distance,
        which is exactly the case colour alone cannot decide. Candidates whose
        patch is flat are dropped: a solid-colour region would otherwise win
        every comparison with distance 0.
        """
        if minimap.size == 0 or not candidates:
            return []
        if minimap.shape[0] != minimap.shape[1]:
            return []
        mask = disc_mask(minimap.shape[0])
        target = palette_signature(minimap, mask)
        if target is None:
            return []
        target_edges = edge_signature(minimap, mask)
        target_texture = edge_share(minimap, mask)

        results: list[tuple[SceneScore, float]] = []
        for meta, px, py in candidates:
            distances: list[float] = []
            edge_distances: list[float] = []
            textures: list[float] = []
            for radius in self.radii:
                sampled = self.sampler.sample(meta, px, py, radius)
                if sampled is None:
                    continue
                patch, valid = sampled
                signature = palette_signature(patch, valid)
                if signature is None:
                    continue
                texture = edge_share(patch, valid)
                if texture < MIN_EDGE_SHARE:
                    # Flat imagery tells us nothing about the scene.
                    continue
                distances.append(signature_distance(target, signature))
                textures.append(texture)
                if target_edges is not None:
                    edges = edge_signature(patch, valid)
                    if edges is not None:
                        edge_distances.append(signature_distance(target_edges, edges))
            if not distances:
                continue
            colour = float(np.mean(distances))
            # A candidate whose tiles are nearly empty (ocean / unrendered
            # patch) has no texture while the minimap always does; penalise the
            # shortfall so blank maps cannot win on a coincidental hue match.
            texture = float(np.mean(textures))
            shortfall = max(0.0, target_texture - texture)
            distance = colour + TEXTURE_PENALTY * shortfall
            edge = float(np.mean(edge_distances)) if edge_distances else 1.0
            results.append((SceneScore(region=meta.region, distance=distance), edge))

        results.sort(key=lambda item: item[0].distance)
        ordered = [item[0] for item in results]
        if len(results) >= 2 and ordered[1].distance - ordered[0].distance < TIE_MARGIN:
            head = results[:2]
            head.sort(key=lambda item: (item[1], item[0].distance))
            ordered[:2] = [item[0] for item in head]
        return ordered


class SceneLock:
    """Hysteresis around :class:`LayeredSceneDetector` scores.

    A scene must win ``confirm`` frames in a row before it is published, and a
    published scene is only replaced after ``release`` frames in a row agree
    that another region fits clearly better.
    """

    def __init__(
        self,
        *,
        confirm: int = 3,
        release: int = 6,
        margin: float = 0.12,
    ) -> None:
        self.confirm = max(1, int(confirm))
        self.release = max(1, int(release))
        self.margin = float(margin)
        self.region: str | None = None
        self._candidate: str | None = None
        self._candidate_streak = 0
        self._release_streak = 0
        self._last_margin = 0.0
        self._last_scores: tuple[SceneScore, ...] = ()

    def reset(self) -> None:
        self.region = None
        self._candidate = None
        self._candidate_streak = 0
        self._release_streak = 0
        self._last_margin = 0.0
        self._last_scores = ()

    def update(self, scores: list[SceneScore]) -> SceneDecision:
        self._last_scores = tuple(scores)
        if len(scores) < 2:
            self._candidate = None
            self._candidate_streak = 0
            self._release_streak = 0
            self._last_margin = 0.0
            if self.region is not None and scores and scores[0].region != self.region:
                # No competition left: the only candidate is the real scene.
                self.region = scores[0].region
            return self.decision()

        best = scores[0]
        margin = float(scores[1].distance - best.distance)
        self._last_margin = max(0.0, margin)
        if margin < self.margin:
            self._candidate = None
            self._candidate_streak = 0
            self._release_streak = 0
            return self.decision()

        if self.region is None:
            if self._candidate == best.region:
                self._candidate_streak += 1
            else:
                self._candidate = best.region
                self._candidate_streak = 1
            if self._candidate_streak >= self.confirm:
                self.region = best.region
                self._candidate = None
                self._candidate_streak = 0
            return self.decision()

        if best.region == self.region:
            self._release_streak = 0
            return self.decision()

        self._release_streak += 1
        if self._release_streak >= self.release:
            self.region = best.region
            self._release_streak = 0
            self._candidate = None
            self._candidate_streak = 0
        return self.decision()

    def decision(self) -> SceneDecision:
        return SceneDecision(
            region=self.region,
            margin=self._last_margin,
            scores=self._last_scores,
        )
