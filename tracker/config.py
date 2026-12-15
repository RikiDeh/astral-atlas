"""Validated application configuration and calibration binding.

The calibration is intentionally *bound* to the screen resolution it was
measured on. If the resolution changes (or the stored ratio no longer round
trips to the stored pixel ROI), the tracker must refuse to run instead of
silently using a wrong scale (PRD FR-2a).
"""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .geometry import GeometryError, Region, RegionRatio, Size

CONFIG_VERSION = 1
DEFAULT_CONFIG_PATH = Path("config.json")
SCALE_SOURCES = frozenset({"manual", "auto", "two_point"})
LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


class ConfigError(RuntimeError):
    """Raised when a config file cannot be read, parsed, or validated."""


class CalibrationError(ConfigError):
    """Raised when calibration is missing or no longer matches the screen."""


def _validate_scale(scale: float | None, source: str | None) -> None:
    if scale is None:
        if source is not None:
            raise ConfigError("scale_source requires a scale_ratio")
        return
    if not isinstance(scale, (int, float)) or isinstance(scale, bool) or scale <= 0:
        raise ConfigError(f"scale_ratio must be a positive number, got {scale!r}")
    if source not in SCALE_SOURCES:
        raise ConfigError(
            f"scale_source must be one of {sorted(SCALE_SOURCES)}, got {source!r}"
        )


@dataclass(frozen=True)
class Calibration:
    """ROI + scale calibration measured on a specific screen resolution."""

    screen: Size
    roi_px: Region
    roi_ratio: RegionRatio
    scale_ratio: float | None = None
    scale_source: str | None = None
    scale_offset: tuple[float, float] | None = None

    def __post_init__(self) -> None:
        try:
            from .geometry import ensure_inside

            ensure_inside(self.roi_px, self.screen)
        except GeometryError as exc:
            raise CalibrationError(str(exc)) from exc
        # Catch hand-edited configs where the ratio and pixel ROI disagree.
        derived = self.roi_ratio.to_region(self.screen)
        if derived != self.roi_px:
            raise CalibrationError(
                "calibration roi_ratio does not match roi_px for the stored screen: "
                f"ratio -> {derived.to_dict()}, roi_px -> {self.roi_px.to_dict()}"
            )
        _validate_scale(self.scale_ratio, self.scale_source)

    @classmethod
    def create(
        cls,
        roi: Region,
        screen: Size,
        scale_ratio: float | None = None,
        scale_source: str | None = None,
        scale_offset: tuple[float, float] | None = None,
    ) -> Calibration:
        ratio = RegionRatio.from_region(roi, screen)
        _validate_scale(scale_ratio, scale_source)
        if scale_offset is not None:
            if len(scale_offset) != 2 or not all(
                isinstance(value, (int, float)) for value in scale_offset
            ):
                raise CalibrationError("scale_offset must be a pair of numbers")
            scale_offset = (float(scale_offset[0]), float(scale_offset[1]))
            if scale_ratio is None:
                raise CalibrationError("scale_offset requires a scale_ratio")
        return cls(
            screen=screen,
            roi_px=roi,
            roi_ratio=ratio,
            scale_ratio=float(scale_ratio) if scale_ratio is not None else None,
            scale_source=scale_source,
            scale_offset=scale_offset,
        )

    def binding_error(self, screen: Size) -> str | None:
        """Return a human-readable mismatch reason, or ``None`` when bound."""
        if screen != self.screen:
            return (
                "calibration was made for "
                f"{self.screen.width}x{self.screen.height}, current screen is "
                f"{screen.width}x{screen.height}; re-run calibration"
            )
        derived = self.roi_ratio.to_region(self.screen)
        if derived != self.roi_px:
            return (
                "calibration ROI no longer matches its stored ratio; re-run calibration"
            )
        return None

    def resolve_roi(self, screen: Size) -> Region:
        """Return the calibrated ROI, refusing mismatched screens."""
        error = self.binding_error(screen)
        if error is not None:
            raise CalibrationError(error)
        return self.roi_px

    def require_scale(self) -> float:
        if self.scale_ratio is None:
            raise CalibrationError(
                "scale_ratio is not set; run calibrate_roi.py --scale-ratio or calibrate_scale.py"
            )
        return self.scale_ratio

    def with_scale(
        self,
        scale_ratio: float,
        source: str,
        offset: tuple[float, float] | None = None,
    ) -> Calibration:
        return Calibration.create(
            roi=self.roi_px,
            screen=self.screen,
            scale_ratio=scale_ratio,
            scale_source=source,
            scale_offset=offset,
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "screen": self.screen.to_dict(),
            "roi_px": self.roi_px.to_dict(),
            "roi_ratio": self.roi_ratio.to_dict(),
            "scale_ratio": self.scale_ratio,
            "scale_source": self.scale_source,
        }
        if self.scale_offset is not None:
            data["scale_offset"] = list(self.scale_offset)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Calibration:
        try:
            screen = Size.from_dict(data["screen"])
            roi_px = Region.from_dict(data["roi_px"])
            roi_ratio = RegionRatio.from_dict(data["roi_ratio"])
        except (KeyError, TypeError) as exc:
            raise CalibrationError(f"invalid calibration payload: {data!r}") from exc
        offset = data.get("scale_offset")
        if offset is not None:
            try:
                offset = (float(offset[0]), float(offset[1]))
            except (TypeError, ValueError, IndexError) as exc:
                raise CalibrationError("scale_offset must be a pair of numbers") from exc
        return cls(
            screen=screen,
            roi_px=roi_px,
            roi_ratio=roi_ratio,
            scale_ratio=data.get("scale_ratio"),
            scale_source=data.get("scale_source"),
            scale_offset=offset,
        )


@dataclass
class CaptureConfig:
    backend: str = "auto"

    def to_dict(self) -> dict[str, Any]:
        return {"backend": self.backend}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CaptureConfig:
        backend = data.get("backend", "auto")
        if not isinstance(backend, str) or not backend.strip():
            raise ConfigError("capture.backend must be a non-empty string")
        return cls(backend=backend.strip().lower())


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765

    def __post_init__(self) -> None:
        if not isinstance(self.host, str) or not self.host.strip():
            raise ConfigError("server.host must be a non-empty string")
        if not isinstance(self.port, int) or isinstance(self.port, bool):
            raise ConfigError("server.port must be an integer")
        if not 1 <= self.port <= 65535:
            raise ConfigError(f"server.port out of range: {self.port}")

    def to_dict(self) -> dict[str, Any]:
        return {"host": self.host, "port": self.port}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ServerConfig:
        return cls(host=data.get("host", "127.0.0.1"), port=data.get("port", 8765))


@dataclass
class TrackingConfig:
    """CV + stability parameters (Phase 0 evidence: valid scores hover ~0.60+)."""

    confidence_threshold: float = 0.53
    lost_lock_after: int = 3
    max_jump_px: float = 400.0
    ema_alpha: float = 0.35
    local_search_radius: int = 180
    mask_inner_radius: int = 26
    mask_outer_radius: int = 86

    def __post_init__(self) -> None:
        if not 0 < self.confidence_threshold <= 1:
            raise ConfigError("tracking.confidence_threshold must be in (0, 1]")
        if not isinstance(self.lost_lock_after, int) or self.lost_lock_after < 1:
            raise ConfigError("tracking.lost_lock_after must be a positive integer")
        if not (self.max_jump_px > 0):
            raise ConfigError("tracking.max_jump_px must be positive")
        if not 0 <= self.ema_alpha <= 1:
            raise ConfigError("tracking.ema_alpha must be in [0, 1]")
        if not isinstance(self.local_search_radius, int) or self.local_search_radius < 1:
            raise ConfigError("tracking.local_search_radius must be a positive integer")
        if not 0 <= self.mask_inner_radius < self.mask_outer_radius:
            raise ConfigError(
                "tracking mask radii must satisfy 0 <= inner_radius < outer_radius"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "confidence_threshold": self.confidence_threshold,
            "lost_lock_after": self.lost_lock_after,
            "max_jump_px": self.max_jump_px,
            "ema_alpha": self.ema_alpha,
            "local_search_radius": self.local_search_radius,
            "mask_inner_radius": self.mask_inner_radius,
            "mask_outer_radius": self.mask_outer_radius,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrackingConfig:
        defaults = cls()
        try:
            return cls(
                confidence_threshold=float(
                    data.get("confidence_threshold", defaults.confidence_threshold)
                ),
                lost_lock_after=int(data.get("lost_lock_after", defaults.lost_lock_after)),
                max_jump_px=float(data.get("max_jump_px", defaults.max_jump_px)),
                ema_alpha=float(data.get("ema_alpha", defaults.ema_alpha)),
                local_search_radius=int(
                    data.get("local_search_radius", defaults.local_search_radius)
                ),
                mask_inner_radius=int(
                    data.get("mask_inner_radius", defaults.mask_inner_radius)
                ),
                mask_outer_radius=int(
                    data.get("mask_outer_radius", defaults.mask_outer_radius)
                ),
            )
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"invalid tracking config: {data!r}") from exc


@dataclass
class AppConfig:
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    tracking: TrackingConfig = field(default_factory=TrackingConfig)
    calibration: Calibration | None = None
    log_level: str = "INFO"
    version: int = CONFIG_VERSION

    def __post_init__(self) -> None:
        if self.version != CONFIG_VERSION:
            raise ConfigError(
                f"unsupported config version {self.version}; expected {CONFIG_VERSION}"
            )
        if self.log_level not in LOG_LEVELS:
            raise ConfigError(
                f"log_level must be one of {sorted(LOG_LEVELS)}, got {self.log_level!r}"
            )

    def require_calibration(self, screen: Size | None = None) -> Calibration:
        if self.calibration is None:
            raise CalibrationError(
                "no calibration found; run scripts/calibrate_roi.py first"
            )
        if screen is not None:
            self.calibration.resolve_roi(screen)
        return self.calibration

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "version": self.version,
            "log_level": self.log_level,
            "capture": self.capture.to_dict(),
            "server": self.server.to_dict(),
            "tracking": self.tracking.to_dict(),
        }
        data["calibration"] = (
            self.calibration.to_dict() if self.calibration is not None else None
        )
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppConfig:
        if not isinstance(data, dict):
            raise ConfigError("config root must be a JSON object")
        calibration_data = data.get("calibration")
        try:
            calibration = (
                Calibration.from_dict(calibration_data)
                if calibration_data is not None
                else None
            )
            return cls(
                version=data.get("version", CONFIG_VERSION),
                log_level=data.get("log_level", "INFO"),
                capture=CaptureConfig.from_dict(data.get("capture", {})),
                server=ServerConfig.from_dict(data.get("server", {})),
                tracking=TrackingConfig.from_dict(data.get("tracking", {})),
                calibration=calibration,
            )
        except (TypeError, KeyError, GeometryError) as exc:
            raise ConfigError(f"invalid config: {exc}") from exc

    @classmethod
    def load(cls, path: str | Path = DEFAULT_CONFIG_PATH) -> AppConfig:
        path = Path(path)
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise ConfigError(f"config file not found: {path}") from exc
        except OSError as exc:
            raise ConfigError(f"cannot read config file {path}: {exc}") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"config file is not valid JSON ({path}): {exc}") from exc
        return cls.from_dict(data)

    @classmethod
    def load_or_default(cls, path: str | Path = DEFAULT_CONFIG_PATH) -> AppConfig:
        try:
            return cls.load(path)
        except ConfigError as exc:
            if isinstance(exc.__cause__, FileNotFoundError):
                return cls()
            raise

    def save(self, path: str | Path = DEFAULT_CONFIG_PATH) -> Path:
        """Write atomically so a crash cannot leave a half-written config."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), indent=2) + "\n"
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
        except BaseException:
            with suppress(OSError):
                os.unlink(temp_name)
            raise
        return path
