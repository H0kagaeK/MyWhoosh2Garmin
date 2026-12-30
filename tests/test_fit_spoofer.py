"""Tests for FIT device spoofing and telemetry backfill."""

from __future__ import annotations

import pytest
from fit_tool.fit_file import FitFile
from fit_tool.profile.messages.device_info_message import DeviceInfoMessage
from fit_tool.profile.messages.file_creator_message import FileCreatorMessage
from fit_tool.profile.messages.file_id_message import FileIdMessage
from fit_tool.profile.messages.lap_message import LapMessage
from fit_tool.profile.messages.session_message import SessionMessage

from mw2gc.config import AppConfig, AppPaths, load_config, save_config
from mw2gc.fit_spoofer import FitSpoofError, inspect_fit_bytes, spoof_fit_bytes
from tests.conftest import build_mywhoosh_fit_bytes


def test_spoof_edge_1040_rewrites_headers_and_backfills_averages() -> None:
    raw = build_mywhoosh_fit_bytes(
        include_hr=True,
        include_power=True,
        include_device_info=True,
        include_sensor_device=True,
        omit_session_averages=True,
    )
    cfg = AppConfig(device_preset="edge_1040", serial_number=3412345678)
    result = spoof_fit_bytes(raw, cfg.build_device_profile())

    assert result.warnings == []
    assert result.summary is not None
    assert result.summary.manufacturer == 1
    assert result.summary.garmin_product == 3843
    assert result.summary.serial_number == 3412345678
    assert result.summary.avg_power == 220
    assert result.summary.avg_heart_rate == 150

    parsed = FitFile.from_bytes(result.spoofed_bytes)
    messages = [r.message for r in parsed.records if not r.is_definition]

    file_ids = [m for m in messages if isinstance(m, FileIdMessage)]
    assert len(file_ids) == 1
    assert file_ids[0].manufacturer == 1
    assert file_ids[0].garmin_product == 3843
    assert file_ids[0].serial_number == 3412345678

    creators = [m for m in messages if isinstance(m, FileCreatorMessage)]
    assert len(creators) == 1
    assert creators[0].software_version == 2419

    devices = [m for m in messages if isinstance(m, DeviceInfoMessage)]
    assert len(devices) == 2
    assert devices[0].device_index == 0
    assert devices[0].manufacturer == 1
    assert devices[0].garmin_product == 3843
    assert devices[0].serial_number == 3412345678
    # Secondary HR strap should remain untouched
    assert devices[1].device_index == 1
    assert devices[1].serial_number == 778899

    sessions = [m for m in messages if isinstance(m, SessionMessage)]
    assert len(sessions) == 1
    assert sessions[0].avg_power == 220
    assert sessions[0].max_power == 240
    assert sessions[0].avg_heart_rate == 150
    assert sessions[0].max_heart_rate == 160
    assert sessions[0].total_work == 660

    laps = [m for m in messages if isinstance(m, LapMessage)]
    assert len(laps) == 1
    assert laps[0].avg_power == 220
    assert laps[0].avg_heart_rate == 150


def test_spoof_inserts_missing_device_info_and_supports_presets() -> None:
    raw = build_mywhoosh_fit_bytes(include_device_info=False, include_sensor_device=False)
    cfg = AppConfig(device_preset="edge_1030_plus", serial_number=3499999999)
    result = spoof_fit_bytes(raw, cfg.build_device_profile())

    summary = inspect_fit_bytes(result.spoofed_bytes)
    assert summary.garmin_product == 3570
    assert summary.serial_number == 3499999999
    assert summary.software_version == 675


def test_spoof_warns_when_hr_or_power_missing() -> None:
    raw = build_mywhoosh_fit_bytes(include_hr=False, include_power=False)
    cfg = AppConfig()
    result = spoof_fit_bytes(raw, cfg.build_device_profile())

    assert len(result.warnings) == 2
    assert any("heart rate" in w.lower() for w in result.warnings)
    assert any("power" in w.lower() for w in result.warnings)


def test_spoof_invalid_bytes_raises_fit_spoof_error() -> None:
    cfg = AppConfig()
    with pytest.raises(FitSpoofError):
        spoof_fit_bytes(b"not-a-valid-fit-file", cfg.build_device_profile())


def test_spoof_vivoactive_and_custom_product_roundtrip(tmp_path) -> None:
    raw = build_mywhoosh_fit_bytes()
    cfg_va = AppConfig(device_preset="vivoactive_4s", serial_number=3400001234)
    res_va = spoof_fit_bytes(raw, cfg_va.build_device_profile())
    assert res_va.summary is not None
    assert res_va.summary.garmin_product == 3224

    paths = AppPaths.from_home(tmp_path)
    cfg_custom = AppConfig(
        device_preset="custom",
        custom_product_id=4625,
        custom_device_name="Custom Garmin (4625)",
        serial_number=3400005678,
    )
    save_config(cfg_custom, paths)
    loaded = load_config(paths)
    profile = loaded.build_device_profile()
    assert profile.product == 4625
    assert profile.display_name == "Custom Garmin (4625)"
    res_custom = spoof_fit_bytes(raw, profile)
    assert res_custom.summary is not None
    assert res_custom.summary.garmin_product == 4625
