"""Configuration, directory layout, device presets, and secure credential storage."""

from __future__ import annotations

import logging
import os
import random
import tomllib
from dataclasses import dataclass
from pathlib import Path

import keyring
from keyring.errors import KeyringError
from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "mw2gc"
KEYRING_MYWHOOSH_USER = "mywhoosh_password"
KEYRING_GARMIN_USER = "garmin_password"

DevicePresetKey = str


@dataclass(frozen=True)
class DeviceProfile:
    """Garmin FIT hardware profile used to rewrite activity metadata."""

    key: str
    display_name: str
    manufacturer: int
    product: int
    software_version: int
    hardware_version: int
    serial_number: int

    @property
    def software_version_float(self) -> float:
        """Return software version formatted for DeviceInfoMessage (e.g. 2419 -> 24.19)."""
        return round(self.software_version / 100.0, 2)


DEVICE_PRESETS: dict[str, dict[str, int | str]] = {
    "edge_1040": {
        "display_name": "Garmin Edge 1040",
        "manufacturer": 1,
        "product": 3843,
        "software_version": 2419,
        "hardware_version": 1,
    },
    "edge_1030_plus": {
        "display_name": "Garmin Edge 1030 Plus",
        "manufacturer": 1,
        "product": 3570,
        "software_version": 675,
        "hardware_version": 1,
    },
    "edge_1050": {
        "display_name": "Garmin Edge 1050",
        "manufacturer": 1,
        "product": 4440,
        "software_version": 1216,
        "hardware_version": 1,
    },
    "edge_540": {
        "display_name": "Garmin Edge 540",
        "manufacturer": 1,
        "product": 4061,
        "software_version": 2419,
        "hardware_version": 1,
    },
    "edge_840": {
        "display_name": "Garmin Edge 840",
        "manufacturer": 1,
        "product": 4062,
        "software_version": 2419,
        "hardware_version": 1,
    },
    "vivoactive_6": {
        "display_name": "Garmin Vivoactive 6",
        "manufacturer": 1,
        "product": 4625,
        "software_version": 1010,
        "hardware_version": 1,
    },
    "vivoactive_5": {
        "display_name": "Garmin Vivoactive 5",
        "manufacturer": 1,
        "product": 4426,
        "software_version": 1114,
        "hardware_version": 1,
    },
    "vivoactive_4": {
        "display_name": "Garmin Vivoactive 4",
        "manufacturer": 1,
        "product": 3225,
        "software_version": 830,
        "hardware_version": 1,
    },
    "vivoactive_4s": {
        "display_name": "Garmin Vivoactive 4S",
        "manufacturer": 1,
        "product": 3224,
        "software_version": 830,
        "hardware_version": 1,
    },
    "vivoactive_3": {
        "display_name": "Garmin Vivoactive 3",
        "manufacturer": 1,
        "product": 2700,
        "software_version": 820,
        "hardware_version": 1,
    },
    "forerunner_265": {
        "display_name": "Garmin Forerunner 265",
        "manufacturer": 1,
        "product": 4257,
        "software_version": 2029,
        "hardware_version": 1,
    },
    "forerunner_965": {
        "display_name": "Garmin Forerunner 965",
        "manufacturer": 1,
        "product": 4315,
        "software_version": 2029,
        "hardware_version": 1,
    },
    "fenix_7": {
        "display_name": "Garmin Fenix 7",
        "manufacturer": 1,
        "product": 3906,
        "software_version": 1816,
        "hardware_version": 1,
    },
    "fenix_8": {
        "display_name": "Garmin Fenix 8",
        "manufacturer": 1,
        "product": 4536,
        "software_version": 1222,
        "hardware_version": 1,
    },
    "custom": {
        "display_name": "Custom Garmin Product ID",
        "manufacturer": 1,
        "product": 3843,
        "software_version": 1000,
        "hardware_version": 1,
    },
}


def get_app_home(home_override: Path | None = None) -> Path:
    """Resolve the application data directory (%LOCALAPPDATA%\\mw2gc or MW2GC_HOME)."""
    if home_override is not None:
        return home_override
    env_home = os.environ.get("MW2GC_HOME")
    if env_home:
        return Path(env_home).expanduser()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "mw2gc"
    return Path.home() / ".config" / "mw2gc"


def generate_synthetic_unit_id() -> int:
    """Generate a plausible 10-digit Garmin Unit ID within uint32z range."""
    return random.randint(3_400_000_000, 3_499_999_999)


class AppConfig(BaseModel):
    """Persisted user configuration loaded from config.toml."""

    mywhoosh_email: str = ""
    mywhoosh_device_name: str = "mw2gc-app"
    garmin_email: str = ""
    device_preset: str = "edge_1040"
    custom_product_id: int = Field(default=3843, ge=1, le=65535)
    custom_device_name: str = "Custom Garmin Device"
    serial_number: int = Field(default_factory=generate_synthetic_unit_id)
    lookback_days: int = Field(default=7, ge=1, le=365)
    poll_interval_minutes: int = Field(default=20, ge=5, le=1440)
    keep_staged_files: bool = True
    notify_on_sync: bool = True

    @field_validator("device_preset")
    @classmethod
    def _validate_preset(cls, value: str) -> str:
        norm = value.strip().lower()
        if norm not in DEVICE_PRESETS:
            valid = ", ".join(DEVICE_PRESETS.keys())
            raise ValueError(f"Unknown device_preset '{value}'. Choose one of: {valid}")
        return norm

    def build_device_profile(self) -> DeviceProfile:
        """Return the active Garmin DeviceProfile for FIT rewriting."""
        preset = DEVICE_PRESETS[self.device_preset]
        if self.device_preset == "custom":
            display_name = self.custom_device_name.strip() or f"Custom Garmin ({self.custom_product_id})"
            product_id = self.custom_product_id
        else:
            display_name = str(preset["display_name"])
            product_id = int(preset["product"])
        return DeviceProfile(
            key=self.device_preset,
            display_name=display_name,
            manufacturer=int(preset["manufacturer"]),
            product=product_id,
            software_version=int(preset["software_version"]),
            hardware_version=int(preset["hardware_version"]),
            serial_number=self.serial_number,
        )


@dataclass(frozen=True)
class AppPaths:
    """Resolved filesystem paths inside the application home directory."""

    home: Path
    config_file: Path
    db_file: Path
    mywhoosh_session_file: Path
    garmin_token_file: Path
    raw_staging_dir: Path
    spoofed_staging_dir: Path
    log_file: Path
    lock_file: Path

    @classmethod
    def from_home(cls, home: Path | None = None) -> AppPaths:
        root = get_app_home(home)
        return cls(
            home=root,
            config_file=root / "config.toml",
            db_file=root / "state.db",
            mywhoosh_session_file=root / "sessions" / "mywhoosh_session.json",
            garmin_token_file=root / "sessions" / "garmin_tokens.json",
            raw_staging_dir=root / "staging" / "raw",
            spoofed_staging_dir=root / "staging" / "spoofed",
            log_file=root / "logs" / "mw2gc.log",
            lock_file=root / "sync.lock",
        )

    def ensure_dirs(self) -> None:
        """Create required directories if they do not exist."""
        for directory in (
            self.home,
            self.mywhoosh_session_file.parent,
            self.raw_staging_dir,
            self.spoofed_staging_dir,
            self.log_file.parent,
        ):
            directory.mkdir(parents=True, exist_ok=True)


def load_config(paths: AppPaths) -> AppConfig:
    """Load config.toml from disk, returning defaults if it does not exist yet."""
    if not paths.config_file.exists():
        return AppConfig()
    with paths.config_file.open("rb") as handle:
        data = tomllib.load(handle)
    return AppConfig.model_validate(data)


def _toml_escape(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def save_config(config: AppConfig, paths: AppPaths) -> None:
    """Write AppConfig to config.toml cleanly."""
    paths.ensure_dirs()
    lines = [
        "# MyWhoosh-to-Garmin (mw2gc) configuration",
        f"mywhoosh_email = {_toml_escape(config.mywhoosh_email)}",
        f"mywhoosh_device_name = {_toml_escape(config.mywhoosh_device_name)}",
        f"garmin_email = {_toml_escape(config.garmin_email)}",
        f"device_preset = {_toml_escape(config.device_preset)}",
        f"custom_product_id = {config.custom_product_id}",
        f"custom_device_name = {_toml_escape(config.custom_device_name)}",
        f"serial_number = {config.serial_number}",
        f"lookback_days = {config.lookback_days}",
        f"poll_interval_minutes = {config.poll_interval_minutes}",
        f"keep_staged_files = {'true' if config.keep_staged_files else 'false'}",
        f"notify_on_sync = {'true' if config.notify_on_sync else 'false'}",
        "",
    ]
    paths.config_file.write_text("\n".join(lines), encoding="utf-8")


def store_secret(key: str, secret: str) -> None:
    """Store a credential in the OS keyring (Windows Credential Manager)."""
    try:
        keyring.set_password(KEYRING_SERVICE, key, secret)
    except KeyringError as exc:
        logger.warning("Could not save credential '%s' to OS keyring: %s", key, exc)


def get_secret(key: str, env_var: str | None = None) -> str | None:
    """Retrieve a credential from env_var override or the OS keyring."""
    if env_var:
        env_val = os.environ.get(env_var)
        if env_val:
            return env_val
    try:
        return keyring.get_password(KEYRING_SERVICE, key)
    except KeyringError as exc:
        logger.debug("OS keyring unavailable for '%s': %s", key, exc)
        return None
