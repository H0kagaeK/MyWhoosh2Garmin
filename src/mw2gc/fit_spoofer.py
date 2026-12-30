"""FIT file device spoofing and telemetry sanitization using fit-tool."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from fit_tool.fit_file import FitFile
from fit_tool.fit_file_builder import FitFileBuilder
from fit_tool.message import Message
from fit_tool.profile.messages.device_info_message import DeviceInfoMessage
from fit_tool.profile.messages.file_creator_message import FileCreatorMessage
from fit_tool.profile.messages.file_id_message import FileIdMessage
from fit_tool.profile.messages.lap_message import LapMessage
from fit_tool.profile.messages.record_message import RecordMessage
from fit_tool.profile.messages.session_message import SessionMessage
from fit_tool.profile.profile_type import FileType

from mw2gc.config import DeviceProfile


class FitSpoofError(RuntimeError):
    """Raised when a FIT file cannot be parsed or rewritten cleanly."""


@dataclass(frozen=True)
class FitSummary:
    """High-level inspection summary of a FIT file."""

    manufacturer: int | None
    product: int | None
    garmin_product: int | None
    serial_number: int | None
    software_version: int | float | None
    record_count: int
    hr_sample_count: int
    power_sample_count: int
    avg_power: int | None
    avg_heart_rate: int | None

    @property
    def has_heart_rate(self) -> bool:
        return self.hr_sample_count > 0

    @property
    def has_power(self) -> bool:
        return self.power_sample_count > 0


@dataclass(frozen=True)
class SpoofResult:
    """Result of spoofing a FIT payload."""

    spoofed_bytes: bytes
    warnings: list[str] = field(default_factory=list)
    summary: FitSummary | None = None


def _valid_positive(values: Iterable[int | float | None]) -> list[float]:
    return [float(v) for v in values if v is not None and v > 0]


def _compute_telemetry_stats(messages: list[Message]) -> tuple[list[float], list[float]]:
    hr_values: list[float] = []
    power_values: list[float] = []
    for msg in messages:
        if isinstance(msg, RecordMessage):
            if msg.heart_rate is not None and msg.heart_rate > 0:
                hr_values.append(float(msg.heart_rate))
            if msg.power is not None and msg.power >= 0:
                power_values.append(float(msg.power))
    return hr_values, power_values


def _clone_fresh_message(msg: Message) -> Message:
    """Copy valid fields from a decoded FIT message into a fresh growable instance."""
    fresh = type(msg)(local_id=msg.local_id)
    for fld in msg.fields:
        if fld.is_valid():
            target_fld = fresh.get_field_by_name(fld.name)
            if target_fld is not None:
                for idx, val in enumerate(fld.encoded_values):
                    target_fld.set_encoded_value(idx, val)
    if getattr(msg, "developer_fields", None):
        fresh.developer_fields = list(msg.developer_fields)
    return fresh


def _backfill_summary_message(
    msg: SessionMessage | LapMessage,
    hr_values: list[float],
    power_values: list[float],
) -> SessionMessage | LapMessage:
    patched = _clone_fresh_message(msg)
    if hr_values:
        if not patched.avg_heart_rate:
            patched.avg_heart_rate = round(sum(hr_values) / len(hr_values))
        if not patched.max_heart_rate:
            patched.max_heart_rate = round(max(hr_values))
    if power_values:
        if not patched.avg_power:
            patched.avg_power = round(sum(power_values) / len(power_values))
        if not patched.max_power:
            patched.max_power = round(max(power_values))
        if hasattr(patched, "total_work") and not patched.total_work:
            elapsed = getattr(patched, "total_timer_time", None) or getattr(
                patched, "total_elapsed_time", None
            )
            if elapsed and elapsed > 0 and patched.avg_power:
                patched.total_work = int(round(patched.avg_power * float(elapsed)))
    return patched  # type: ignore[return-value]


def _patch_file_id(msg: FileIdMessage, profile: DeviceProfile) -> FileIdMessage:
    patched: FileIdMessage = _clone_fresh_message(msg)  # type: ignore[assignment]
    if patched.type is None:
        patched.type = FileType.ACTIVITY
    patched.manufacturer = profile.manufacturer
    patched.product = profile.product
    patched.garmin_product = profile.product
    patched.serial_number = profile.serial_number
    return patched


def _patch_file_creator(
    msg: FileCreatorMessage, profile: DeviceProfile
) -> FileCreatorMessage:
    patched: FileCreatorMessage = _clone_fresh_message(msg)  # type: ignore[assignment]
    patched.software_version = profile.software_version
    patched.hardware_version = profile.hardware_version
    return patched


def _patch_primary_device_info(
    msg: DeviceInfoMessage,
    profile: DeviceProfile,
    fallback_timestamp: int | None,
) -> DeviceInfoMessage:
    patched: DeviceInfoMessage = _clone_fresh_message(msg)  # type: ignore[assignment]
    patched.device_index = 0
    patched.manufacturer = profile.manufacturer
    patched.product = profile.product
    patched.garmin_product = profile.product
    patched.serial_number = profile.serial_number
    patched.software_version = profile.software_version_float
    patched.hardware_version = profile.hardware_version
    if patched.timestamp is None and fallback_timestamp is not None:
        patched.timestamp = fallback_timestamp
    return patched


def inspect_fit_bytes(raw_bytes: bytes) -> FitSummary:
    """Parse FIT bytes and return key device metadata and telemetry counts."""
    try:
        fit_file = FitFile.from_bytes(raw_bytes)
    except Exception as exc:
        raise FitSpoofError(f"Failed to parse FIT file: {exc}") from exc

    messages = [record.message for record in fit_file.records if not record.is_definition]
    manufacturer = None
    product = None
    garmin_product = None
    serial_number = None
    software_version: int | float | None = None
    avg_power = None
    avg_heart_rate = None
    record_count = 0
    hr_count = 0
    power_count = 0

    for msg in messages:
        if isinstance(msg, FileIdMessage):
            manufacturer = msg.manufacturer
            product = msg.product
            garmin_product = msg.garmin_product
            serial_number = msg.serial_number
        elif isinstance(msg, FileCreatorMessage) and software_version is None:
            software_version = msg.software_version
        elif isinstance(msg, DeviceInfoMessage) and (msg.device_index in (None, 0)):
            if software_version is None:
                software_version = msg.software_version
        elif isinstance(msg, RecordMessage):
            record_count += 1
            if msg.heart_rate is not None and msg.heart_rate > 0:
                hr_count += 1
            if msg.power is not None and msg.power > 0:
                power_count += 1
        elif isinstance(msg, SessionMessage):
            avg_power = msg.avg_power
            avg_heart_rate = msg.avg_heart_rate

    return FitSummary(
        manufacturer=manufacturer,
        product=product,
        garmin_product=garmin_product,
        serial_number=serial_number,
        software_version=software_version,
        record_count=record_count,
        hr_sample_count=hr_count,
        power_sample_count=power_count,
        avg_power=avg_power,
        avg_heart_rate=avg_heart_rate,
    )


def spoof_fit_bytes(raw_bytes: bytes, profile: DeviceProfile) -> SpoofResult:
    """Rewrite a FIT file so it appears to originate from the configured Garmin device."""
    try:
        fit_file = FitFile.from_bytes(raw_bytes)
    except Exception as exc:
        raise FitSpoofError(f"Failed to parse raw FIT file: {exc}") from exc

    messages: list[Message] = [
        record.message for record in fit_file.records if not record.is_definition
    ]
    if not messages:
        raise FitSpoofError("FIT file contains no data messages.")

    hr_values, power_values = _compute_telemetry_stats(messages)
    warnings: list[str] = []
    if not hr_values:
        warnings.append(
            "No heart rate samples found; Garmin Connect will likely assign Training Load = 0."
        )
    if not _valid_positive(power_values):
        warnings.append(
            "No positive power samples found; Garmin cycling Training Load requires power + heart rate."
        )

    saw_file_id = False
    saw_file_creator = False
    saw_primary_device = False
    file_created_ts: int | None = None
    patched_messages: list[Message] = []

    for msg in messages:
        if isinstance(msg, FileIdMessage):
            file_created_ts = msg.time_created
            patched_messages.append(_patch_file_id(msg, profile))
            saw_file_id = True
        elif isinstance(msg, FileCreatorMessage):
            patched_messages.append(_patch_file_creator(msg, profile))
            saw_file_creator = True
        elif isinstance(msg, DeviceInfoMessage) and not saw_primary_device and msg.device_index in (None, 0):
            patched_messages.append(_patch_primary_device_info(msg, profile, file_created_ts))
            saw_primary_device = True
        elif isinstance(msg, (SessionMessage, LapMessage)):
            patched_messages.append(_backfill_summary_message(msg, hr_values, power_values))
        else:
            patched_messages.append(msg)

    output_messages: list[Message] = []
    if not saw_file_id:
        output_messages.append(_patch_file_id(FileIdMessage(), profile))

    for msg in patched_messages:
        output_messages.append(msg)
        if isinstance(msg, FileIdMessage):
            if not saw_file_creator:
                output_messages.append(_patch_file_creator(FileCreatorMessage(), profile))
                saw_file_creator = True
            if not saw_primary_device:
                output_messages.append(
                    _patch_primary_device_info(DeviceInfoMessage(), profile, file_created_ts)
                )
                saw_primary_device = True

    if not saw_file_creator:
        output_messages.insert(
            1 if len(output_messages) > 0 else 0,
            _patch_file_creator(FileCreatorMessage(), profile),
        )

    if not saw_primary_device:
        output_messages.insert(
            2 if len(output_messages) > 1 else len(output_messages),
            _patch_primary_device_info(DeviceInfoMessage(), profile, file_created_ts),
        )

    try:
        builder = FitFileBuilder(auto_define=True)
        for msg in output_messages:
            builder.add(msg)
        spoofed_bytes = builder.build().to_bytes()
    except Exception as exc:
        raise FitSpoofError(f"Failed to serialize spoofed FIT file: {exc}") from exc

    summary = inspect_fit_bytes(spoofed_bytes)
    return SpoofResult(spoofed_bytes=spoofed_bytes, warnings=warnings, summary=summary)
