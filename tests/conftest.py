"""Shared test helpers and synthetic FIT builders."""

from __future__ import annotations

from fit_tool.fit_file_builder import FitFileBuilder
from fit_tool.profile.messages.device_info_message import DeviceInfoMessage
from fit_tool.profile.messages.file_id_message import FileIdMessage
from fit_tool.profile.messages.lap_message import LapMessage
from fit_tool.profile.messages.record_message import RecordMessage
from fit_tool.profile.messages.session_message import SessionMessage
from fit_tool.profile.profile_type import FileType, Manufacturer, Sport, SubSport


def build_mywhoosh_fit_bytes(
    *,
    include_hr: bool = True,
    include_power: bool = True,
    include_device_info: bool = True,
    include_sensor_device: bool = True,
    omit_session_averages: bool = True,
) -> bytes:
    """Create a realistic synthetic MyWhoosh-like FIT file in memory."""
    base_ts = 1_735_000_000_000
    builder = FitFileBuilder(auto_define=True)

    file_id = FileIdMessage()
    file_id.type = FileType.ACTIVITY
    file_id.manufacturer = Manufacturer.DEVELOPMENT.value
    file_id.product = 999
    file_id.serial_number = 0
    file_id.time_created = base_ts
    builder.add(file_id)

    if include_device_info:
        primary_dev = DeviceInfoMessage()
        primary_dev.device_index = 0
        primary_dev.manufacturer = Manufacturer.DEVELOPMENT.value
        primary_dev.product = 999
        primary_dev.serial_number = 0
        primary_dev.timestamp = base_ts
        builder.add(primary_dev)

    if include_sensor_device:
        hr_strap = DeviceInfoMessage()
        hr_strap.device_index = 1
        hr_strap.manufacturer = Manufacturer.GARMIN.value
        hr_strap.product = 1234
        hr_strap.serial_number = 778899
        hr_strap.timestamp = base_ts
        builder.add(hr_strap)

    powers = [200, 220, 240]
    hrs = [140, 150, 160]
    for idx in range(3):
        rec = RecordMessage()
        rec.timestamp = base_ts + idx * 1000
        if include_hr:
            rec.heart_rate = hrs[idx]
        if include_power:
            rec.power = powers[idx]
        rec.cadence = 90
        rec.speed = 9.5
        builder.add(rec)

    lap = LapMessage()
    lap.timestamp = base_ts + 3000
    lap.start_time = base_ts
    lap.total_elapsed_time = 3.0
    lap.total_timer_time = 3.0
    if not omit_session_averages:
        lap.avg_power = 220
        lap.avg_heart_rate = 150
    builder.add(lap)

    session = SessionMessage()
    session.timestamp = base_ts + 3000
    session.start_time = base_ts
    session.total_elapsed_time = 3.0
    session.total_timer_time = 3.0
    session.sport = Sport.CYCLING
    session.sub_sport = SubSport.VIRTUAL_ACTIVITY
    if not omit_session_averages:
        session.avg_power = 220
        session.max_power = 240
        session.avg_heart_rate = 150
        session.max_heart_rate = 160
        session.total_work = 660
    builder.add(session)

    return builder.build().to_bytes()
