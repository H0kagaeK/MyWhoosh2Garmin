"""End-to-end sync orchestrator: MyWhoosh harvest -> FIT spoof -> Garmin upload."""

from __future__ import annotations

import hashlib
import logging
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timezone
from pathlib import Path
from typing import Callable, Iterator, Literal

from mw2gc.config import AppConfig, AppPaths
from mw2gc.fit_spoofer import FitSpoofError, spoof_fit_bytes
from mw2gc.garmin_uploader import (
    GarminActivitySummary,
    GarminRateLimitError,
    GarminReauthRequiredError,
    GarminUploader,
    GarminUploaderError,
)
from mw2gc.mywhoosh_client import (
    HarvestedActivity,
    MyWhooshAuthRequiredError,
    MyWhooshHarvester,
    MyWhooshHarvesterError,
)
from mw2gc.state_db import StateStore

logger = logging.getLogger(__name__)


class SyncLockError(RuntimeError):
    """Raised when another sync process holds the lock."""


@dataclass(frozen=True)
class RideProcessResult:
    """Detailed outcome for a single ride processed during sync/upload."""

    activity_id: str
    title: str
    distance_km: float | None
    duration_seconds: float | None
    avg_power_watts: float | None
    avg_heart_rate_bpm: float | None
    outcome: Literal["uploaded", "duplicate", "dry_run", "failed"]
    garmin_activity_id: str | None = None
    warnings: list[str] = field(default_factory=list)
    error_message: str | None = None


@dataclass
class SyncSummary:
    """Counts and diagnostics produced by a single sync run."""

    discovered: int = 0
    skipped_already_synced: int = 0
    uploaded: int = 0
    duplicates: int = 0
    dry_run_spoofed: int = 0
    failed: int = 0
    spoofed_device_name: str = "Garmin Device"
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    auth_blocked: str | None = None
    items: list[RideProcessResult] = field(default_factory=list)

    @property
    def total_distance_km(self) -> float:
        return sum(
            item.distance_km or 0.0
            for item in self.items
            if item.outcome in ("uploaded", "dry_run")
        )

    @property
    def total_duration_seconds(self) -> float:
        return sum(
            item.duration_seconds or 0.0
            for item in self.items
            if item.outcome in ("uploaded", "dry_run")
        )

    @property
    def overall_status(self) -> Literal["success", "partial", "failed", "empty"]:
        if not self.items and not self.errors:
            return "empty"
        if self.failed == 0 and not self.errors:
            return "success"
        if self.uploaded > 0 or self.dry_run_spoofed > 0 or self.duplicates > 0:
            return "partial"
        return "failed"


@dataclass(frozen=True)
class RideCandidate:
    """MyWhoosh ride paired with local DB and Garmin Connect status for GUI selection."""

    activity: HarvestedActivity
    local_status: str | None
    already_on_garmin: bool
    garmin_match_name: str | None = None

    @property
    def needs_upload(self) -> bool:
        return not self.already_on_garmin and self.local_status not in ("uploaded", "duplicate")

    @property
    def display_status(self) -> str:
        if self.local_status == "uploaded":
            return "Uploaded"
        if self.local_status == "duplicate":
            return "Duplicate"
        if self.already_on_garmin:
            return "Already on Garmin"
        if self.local_status == "dry_run":
            return "Spoofed (Local)"
        if self.local_status == "failed":
            return "Failed (Retry)"
        return "Not Uploaded"


def _safe_filename(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")
    return cleaned or "activity"


@contextmanager
def acquire_sync_lock(lock_file: Path) -> Iterator[None]:
    """Acquire an exclusive lock file to prevent overlapping scheduled runs."""
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
    except FileExistsError as exc:
        raise SyncLockError(
            f"Sync already in progress (lock file exists: {lock_file})."
        ) from exc
    try:
        yield
    finally:
        try:
            lock_file.unlink(missing_ok=True)
        except OSError:
            pass


class SyncService:
    """Coordinates harvesting, FIT spoofing, Garmin upload, and state tracking."""

    def __init__(
        self,
        *,
        config: AppConfig,
        paths: AppPaths,
        state_store: StateStore,
        harvester: MyWhooshHarvester,
        uploader: GarminUploader,
        notifier: Callable[[str, str], None] | None = None,
    ) -> None:
        self.config = config
        self.paths = paths
        self.state_store = state_store
        self.harvester = harvester
        self.uploader = uploader
        self.notifier = notifier

    def _notify(self, title: str, message: str) -> None:
        if self.config.notify_on_sync and self.notifier is not None:
            try:
                self.notifier(title, message)
            except Exception as exc:
                logger.debug("Notification failed: %s", exc)

    def run_sync(
        self,
        *,
        dry_run: bool = False,
        limit: int | None = None,
        force_id: str | None = None,
        ignore_circuit_breaker: bool = False,
    ) -> SyncSummary:
        """Execute one full harvest -> spoof -> upload pass."""
        self.paths.ensure_dirs()
        summary = SyncSummary()

        with acquire_sync_lock(self.paths.lock_file):
            if not dry_run and not ignore_circuit_breaker:
                blocked = self.state_store.get_garmin_auth_block()
                if blocked:
                    summary.auth_blocked = blocked
                    summary.errors.append(
                        f"Garmin uploads paused by circuit breaker: {blocked}. "
                        "Run `mw2gc auth garmin` to re-authenticate."
                    )
                    return summary

            try:
                activities = self.harvester.list_recent_activities(
                    lookback_days=self.config.lookback_days,
                    limit=limit,
                )
            except MyWhooshAuthRequiredError as exc:
                msg = str(exc)
                summary.auth_blocked = msg
                summary.errors.append(msg)
                self._notify("MyWhoosh Re-Auth Needed", msg)
                return summary
            except MyWhooshHarvesterError as exc:
                msg = str(exc)
                summary.errors.append(msg)
                logger.error("MyWhoosh harvest error: %s", msg)
                return summary

            if force_id is not None:
                activities = [a for a in activities if a.activity_id == force_id]

            summary.discovered = len(activities)
            profile = self.config.build_device_profile()
            summary.spoofed_device_name = profile.display_name

            for activity in activities:
                if force_id is None and self.state_store.is_activity_done(activity.activity_id):
                    summary.skipped_already_synced += 1
                    continue

                outcome = self._process_single_activity(
                    activity=activity,
                    profile=profile,
                    dry_run=dry_run,
                    summary=summary,
                )
                if outcome == "abort_auth":
                    break

            self.state_store.record_last_sync()

        if not dry_run and summary.uploaded > 0:
            self._notify(
                "MyWhoosh -> Garmin Synced",
                f"Uploaded {summary.uploaded} ride(s) as {profile.display_name}.",
            )
        return summary

    def fetch_ride_candidates(
        self,
        *,
        lookback_days: int | None = None,
        check_garmin: bool = True,
        limit: int | None = None,
    ) -> tuple[list[RideCandidate], str | None]:
        """Fetch recent MyWhoosh rides and cross-check local DB + Garmin Connect."""
        days = lookback_days if lookback_days is not None else self.config.lookback_days
        activities = self.harvester.list_recent_activities(lookback_days=days, limit=limit)

        garmin_activities: list[GarminActivitySummary] = []
        garmin_warning: str | None = None
        if check_garmin:
            try:
                garmin_activities = self.uploader.list_recent_activities(limit=60)
            except (GarminReauthRequiredError, GarminRateLimitError, GarminUploaderError) as exc:
                garmin_warning = f"Could not cross-check Garmin Connect ({exc}); showing local status only."

        candidates: list[RideCandidate] = []
        for act in activities:
            rec = self.state_store.get_activity(act.activity_id)
            local_status = rec.status if rec is not None else None
            match = _find_garmin_match(act.started_at, garmin_activities)
            candidates.append(
                RideCandidate(
                    activity=act,
                    local_status=local_status,
                    already_on_garmin=match is not None,
                    garmin_match_name=match.name if match is not None else None,
                )
            )
        return candidates, garmin_warning

    def process_selected_rides(
        self,
        activities: list[HarvestedActivity],
        *,
        dry_run: bool = False,
        progress_callback: Callable[[int, int, HarvestedActivity, str], None] | None = None,
    ) -> SyncSummary:
        """Download, spoof, and optionally upload only the user-selected rides."""
        self.paths.ensure_dirs()
        profile = self.config.build_device_profile()
        summary = SyncSummary(
            discovered=len(activities),
            spoofed_device_name=profile.display_name,
        )

        with acquire_sync_lock(self.paths.lock_file):
            total = len(activities)
            for idx, activity in enumerate(activities, start=1):
                if progress_callback is not None:
                    progress_callback(idx, total, activity, "starting")
                outcome = self._process_single_activity(
                    activity=activity,
                    profile=profile,
                    dry_run=dry_run,
                    summary=summary,
                )
                if progress_callback is not None:
                    progress_callback(idx, total, activity, outcome)
                if outcome == "abort_auth":
                    break
            self.state_store.record_last_sync()

        return summary

    def _process_single_activity(
        self,
        *,
        activity: HarvestedActivity,
        profile,
        dry_run: bool,
        summary: SyncSummary,
    ) -> str:
        safe_id = _safe_filename(activity.activity_id)
        raw_path = self.paths.raw_staging_dir / f"{safe_id}.fit"
        spoofed_path = self.paths.spoofed_staging_dir / f"{safe_id}_{profile.key}.fit"
        started_iso = activity.started_at.isoformat()

        try:
            raw_bytes = self.harvester.download_fit_bytes(activity)
            raw_sha256 = hashlib.sha256(raw_bytes).hexdigest()
            raw_path.write_bytes(raw_bytes)

            spoof_result = spoof_fit_bytes(raw_bytes, profile)
            for warn in spoof_result.warnings:
                summary.warnings.append(f"[{activity.activity_id}] {warn}")
            spoofed_path.write_bytes(spoof_result.spoofed_bytes)

            avg_pwr = activity.avg_power_watts
            if avg_pwr is None and spoof_result.summary is not None and spoof_result.summary.avg_power is not None:
                avg_pwr = float(spoof_result.summary.avg_power)
            avg_hr = activity.avg_heart_rate_bpm
            if avg_hr is None and spoof_result.summary is not None and spoof_result.summary.avg_heart_rate is not None:
                avg_hr = float(spoof_result.summary.avg_heart_rate)

            if dry_run:
                self.state_store.upsert_activity(
                    mywhoosh_id=activity.activity_id,
                    title=activity.title,
                    started_at=started_iso,
                    status="dry_run",
                    raw_fit_path=str(raw_path),
                    spoofed_fit_path=str(spoofed_path),
                    raw_fit_sha256=raw_sha256,
                    increment_attempts=False,
                )
                summary.dry_run_spoofed += 1
                summary.items.append(
                    RideProcessResult(
                        activity_id=activity.activity_id,
                        title=activity.title,
                        distance_km=activity.distance_km,
                        duration_seconds=activity.duration_seconds,
                        avg_power_watts=avg_pwr,
                        avg_heart_rate_bpm=avg_hr,
                        outcome="dry_run",
                        warnings=list(spoof_result.warnings),
                    )
                )
                return "ok"

            upload_result = self.uploader.upload_fit(spoofed_path)
            status = "uploaded" if upload_result.outcome == "uploaded" else "duplicate"
            self.state_store.upsert_activity(
                mywhoosh_id=activity.activity_id,
                title=activity.title,
                started_at=started_iso,
                status=status,
                raw_fit_path=str(raw_path),
                spoofed_fit_path=str(spoofed_path),
                raw_fit_sha256=raw_sha256,
                garmin_activity_id=upload_result.garmin_activity_id,
                error_message=None,
            )
            if status == "uploaded":
                summary.uploaded += 1
            else:
                summary.duplicates += 1
            summary.items.append(
                RideProcessResult(
                    activity_id=activity.activity_id,
                    title=activity.title,
                    distance_km=activity.distance_km,
                    duration_seconds=activity.duration_seconds,
                    avg_power_watts=avg_pwr,
                    avg_heart_rate_bpm=avg_hr,
                    outcome=status,
                    garmin_activity_id=upload_result.garmin_activity_id,
                    warnings=list(spoof_result.warnings),
                )
            )

            if not self.config.keep_staged_files:
                raw_path.unlink(missing_ok=True)
                spoofed_path.unlink(missing_ok=True)
            return "ok"

        except (GarminReauthRequiredError, GarminRateLimitError) as exc:
            msg = str(exc)
            self.state_store.set_garmin_auth_block(msg)
            self.state_store.upsert_activity(
                mywhoosh_id=activity.activity_id,
                title=activity.title,
                started_at=started_iso,
                status="failed",
                raw_fit_path=str(raw_path) if raw_path.exists() else None,
                spoofed_fit_path=str(spoofed_path) if spoofed_path.exists() else None,
                error_message=msg,
            )
            summary.failed += 1
            summary.auth_blocked = msg
            summary.errors.append(msg)
            summary.items.append(
                RideProcessResult(
                    activity_id=activity.activity_id,
                    title=activity.title,
                    distance_km=activity.distance_km,
                    duration_seconds=activity.duration_seconds,
                    avg_power_watts=activity.avg_power_watts,
                    avg_heart_rate_bpm=activity.avg_heart_rate_bpm,
                    outcome="failed",
                    error_message=msg,
                )
            )
            self._notify("Garmin Auth Action Required", msg)
            return "abort_auth"

        except (MyWhooshHarvesterError, FitSpoofError, GarminUploaderError, OSError) as exc:
            msg = f"[{activity.activity_id}] {exc}"
            logger.error("Failed processing activity %s: %s", activity.activity_id, exc)
            self.state_store.upsert_activity(
                mywhoosh_id=activity.activity_id,
                title=activity.title,
                started_at=started_iso,
                status="failed",
                raw_fit_path=str(raw_path) if raw_path.exists() else None,
                spoofed_fit_path=str(spoofed_path) if spoofed_path.exists() else None,
                error_message=str(exc),
            )
            summary.failed += 1
            summary.errors.append(msg)
            summary.items.append(
                RideProcessResult(
                    activity_id=activity.activity_id,
                    title=activity.title,
                    distance_km=activity.distance_km,
                    duration_seconds=activity.duration_seconds,
                    avg_power_watts=activity.avg_power_watts,
                    avg_heart_rate_bpm=activity.avg_heart_rate_bpm,
                    outcome="failed",
                    error_message=str(exc),
                )
            )
            return "continue"


def _find_garmin_match(
    started_at,
    garmin_activities: list[GarminActivitySummary],
    tolerance_seconds: float = 180.0,
) -> GarminActivitySummary | None:
    if not garmin_activities:
        return None
    target_utc = (
        started_at.astimezone(timezone.utc)
        if started_at.tzinfo is not None
        else started_at.replace(tzinfo=timezone.utc)
    )
    for item in garmin_activities:
        delta = abs((item.start_time_utc - target_utc).total_seconds())
        if delta <= tolerance_seconds:
            return item
    return None
