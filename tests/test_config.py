from __future__ import annotations

import json

import pytest

from tracker.config import (
    AppConfig,
    Calibration,
    CalibrationError,
    ConfigError,
    ServerConfig,
    TrackingConfig,
)
from tracker.geometry import Region, RegionRatio, Size


def make_calibration() -> Calibration:
    return Calibration.create(
        roi=Region(1500, 60, 260, 240),
        screen=Size(1920, 1080),
        scale_ratio=2.5,
        scale_source="manual",
    )


def test_calibration_binds_to_screen_and_ratio() -> None:
    calibration = make_calibration()
    screen = Size(1920, 1080)
    assert calibration.resolve_roi(screen) == Region(1500, 60, 260, 240)
    assert calibration.binding_error(screen) is None
    assert calibration.require_scale() == 2.5

    other = Size(2560, 1440)
    assert calibration.binding_error(other) is not None
    with pytest.raises(CalibrationError, match="re-run calibration"):
        calibration.resolve_roi(other)


def test_calibration_rejects_tampered_ratio() -> None:
    with pytest.raises(CalibrationError, match="does not match"):
        Calibration(
            screen=Size(1920, 1080),
            roi_px=Region(1500, 60, 260, 240),
            roi_ratio=RegionRatio(0.5, 0.5, 0.1, 0.1),
        )


def test_calibration_rejects_bad_scale() -> None:
    with pytest.raises(ConfigError):
        Calibration.create(
            roi=Region(0, 0, 10, 10),
            screen=Size(100, 100),
            scale_ratio=None,
            scale_source="manual",
        )
    with pytest.raises(ConfigError):
        Calibration.create(
            roi=Region(0, 0, 10, 10),
            screen=Size(100, 100),
            scale_ratio=2.0,
            scale_source="guess",
        )
    with pytest.raises(ConfigError):
        Calibration.create(
            roi=Region(0, 0, 10, 10),
            screen=Size(100, 100),
            scale_ratio=0,
            scale_source="manual",
        )
    with pytest.raises(CalibrationError, match="requires a scale_ratio"):
        Calibration.create(
            roi=Region(0, 0, 10, 10),
            screen=Size(100, 100),
            scale_offset=(1.0, 2.0),
        )


def test_calibration_serialization_round_trip() -> None:
    calibration = make_calibration()
    assert Calibration.from_dict(calibration.to_dict()) == calibration

    with_offset = calibration.with_scale(3.0, "two_point", (10.5, -4.0))
    restored = Calibration.from_dict(with_offset.to_dict())
    assert restored.scale_offset == (10.5, -4.0)
    assert restored.scale_source == "two_point"


def test_config_save_and_load_round_trip(tmp_path) -> None:
    config = AppConfig()
    config.calibration = make_calibration()
    config.capture.backend = "grim"
    config.server = ServerConfig(host="0.0.0.0", port=9000)
    path = config.save(tmp_path / "nested" / "config.json")

    assert path.is_file()
    assert not list(path.parent.glob("*.tmp"))
    loaded = AppConfig.load(path)
    assert loaded.to_dict() == config.to_dict()
    assert loaded.require_calibration(Size(1920, 1080)).roi_px.width == 260


def test_load_or_default_handles_missing_file(tmp_path) -> None:
    config = AppConfig.load_or_default(tmp_path / "missing.json")
    assert config.calibration is None
    assert config.capture.backend == "auto"
    assert config.server.host == "127.0.0.1"


def test_load_rejects_broken_json(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid JSON"):
        AppConfig.load(path)


def test_load_rejects_bad_values(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"server": {"port": 70000}}), encoding="utf-8")
    with pytest.raises(ConfigError, match="port out of range"):
        AppConfig.load(path)

    path.write_text(json.dumps({"version": 99}), encoding="utf-8")
    with pytest.raises(ConfigError, match="unsupported config version"):
        AppConfig.load(path)

    path.write_text(json.dumps({"log_level": "LOUD"}), encoding="utf-8")
    with pytest.raises(ConfigError, match="log_level"):
        AppConfig.load(path)


def test_require_calibration_without_data() -> None:
    with pytest.raises(CalibrationError, match="calibrate_roi.py"):
        AppConfig().require_calibration()


def test_unknown_keys_are_ignored_for_forward_compatibility(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"log_level": "DEBUG", "future_section": {"x": 1}}),
        encoding="utf-8",
    )
    assert AppConfig.load(path).log_level == "DEBUG"


def test_tracking_defaults_serialize_and_load() -> None:
    config = AppConfig()
    assert config.tracking.confidence_threshold == 0.48
    assert config.tracking.mask_inner_radius == 26
    assert config.tracking.mask_outer_radius == 86
    payload = config.to_dict()
    assert payload["tracking"]["local_search_radius"] == 180
    assert AppConfig.from_dict(payload).tracking == config.tracking

    custom = TrackingConfig(
        confidence_threshold=0.55,
        lost_lock_after=5,
        max_jump_px=250,
        ema_alpha=0.2,
        local_search_radius=120,
        mask_inner_radius=30,
        mask_outer_radius=90,
    )
    config.tracking = custom
    assert AppConfig.from_dict(config.to_dict()).tracking == custom


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"confidence_threshold": 0}, "confidence_threshold"),
        ({"confidence_threshold": 1.2}, "confidence_threshold"),
        ({"lost_lock_after": 0}, "lost_lock_after"),
        ({"max_jump_px": -1}, "max_jump_px"),
        ({"ema_alpha": 1.5}, "ema_alpha"),
        ({"local_search_radius": 0}, "local_search_radius"),
        ({"mask_inner_radius": 90, "mask_outer_radius": 80}, "mask radii"),
    ],
)
def test_tracking_validation(kwargs, message) -> None:
    with pytest.raises(ConfigError, match=message):
        TrackingConfig(**kwargs)
