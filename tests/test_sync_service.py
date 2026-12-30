"""End-to-end mocked tests for SyncService."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from mw2gc.config import AppConfig, AppPaths
from mw2gc.garmin_uploader import (
    GarminActivitySummary,
    GarminReauthRequiredError,
    UploadResult,
)
from mw2gc.mywhoosh_client import HarvestedActivity, MyWhooshAuthRequiredError
from mw2gc.state_db import StateStore
from mw2gc.sync_service import SyncLockError, SyncService, acquire_sync_lock
from tests.conftest import build_mywhoosh_fit_bytes


class FakeHarvester:
    def __init__(self, activities: list[HarvestedActivity], payloads: dict[str, bytes], auth_error: Exception | None = None) -> None:
        self._activities = activities
        self._payloads = payloads
        self._auth_error = auth_error
        self.downloaded: list[str] = []

    def list_recent_activities(self, lookback_days: int, limit: int | None = None) -> list[HarvestedActivity]:
        if self._auth_error is not None:
            raise self._auth_error
        items = self._activities[:limit] if limit is not None else list(self._activities)
        return items

    def download_fit_bytes(self, activity: HarvestedActivity) -> bytes:
        self.downloaded.append(activity.activity_id)
        return self._payloads[activity.activity_id]


class FakeUploader:
    def __init__(
        self,
        outcomes: dict[str, UploadResult | Exception],
        recent_garmin: list[GarminActivitySummary] | Exception | None = None,
    ) -> None:
        self._outcomes = outcomes
        self._recent_garmin = recent_garmin if recent_garmin is not None else []
        self.uploaded_paths: list[Path] = []

    def list_recent_activities(self, limit: int = 50) -> list[GarminActivitySummary]:
        if isinstance(self._recent_garmin, Exception):
            raise self._recent_garmin
        return self._recent_garmin[:limit]

    def upload_fit(self, fit_path: Path) -> UploadResult:
        self.uploaded_paths.append(fit_path)
        for key, outcome in self._outcomes.items():
            if key in fit_path.name:
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome
        return UploadResult(outcome="uploaded", garmin_activity_id="111")


def _make_activity(aid: str, title: str = "Indoor Ride") -> HarvestedActivity:
    return HarvestedActivity(
        activity_id=aid,
        title=title,
        started_at=datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc),
        distance_km=32.5,
        duration_seconds=3600.0,
        sport_type="cycling",
    )


def test_sync_service_happy_path_duplicate_and_idempotency(tmp_path: Path) -> None:
    paths = AppPaths.from_home(tmp_path)
    config = AppConfig(serial_number=3455555555)
    store = StateStore(paths.db_file)

    raw_fit = build_mywhoosh_fit_bytes()
    harvester = FakeHarvester(
        activities=[_make_activity("mw-1", "Morning Tempo"), _make_activity("mw-2", "Evening Spin")],
        payloads={"mw-1": raw_fit, "mw-2": raw_fit},
    )
    uploader = FakeUploader(
        outcomes={
            "mw-1": UploadResult(outcome="uploaded", garmin_activity_id="gc-101"),
            "mw-2": UploadResult(outcome="duplicate"),
        }
    )
    notifications: list[tuple[str, str]] = []

    svc = SyncService(
        config=config,
        paths=paths,
        state_store=store,
        harvester=harvester,
        uploader=uploader,
        notifier=lambda t, m: notifications.append((t, m)),
    )

    summary = svc.run_sync()
    assert summary.discovered == 2
    assert summary.uploaded == 1
    assert summary.duplicates == 1
    assert summary.failed == 0
    assert summary.overall_status == "success"
    assert len(summary.items) == 2
    assert summary.total_distance_km == pytest.approx(32.5)
    assert summary.total_duration_seconds == pytest.approx(3600.0)
    assert len(notifications) == 1
    assert len(uploader.uploaded_paths) == 2

    # Second run skips both already-processed rides
    summary2 = svc.run_sync()
    assert summary2.discovered == 2
    assert summary2.skipped_already_synced == 2
    assert summary2.uploaded == 0
    assert len(uploader.uploaded_paths) == 2


def test_sync_service_dry_run_does_not_upload(tmp_path: Path) -> None:
    paths = AppPaths.from_home(tmp_path)
    config = AppConfig()
    store = StateStore(paths.db_file)
    raw_fit = build_mywhoosh_fit_bytes()

    harvester = FakeHarvester(activities=[_make_activity("mw-dry")], payloads={"mw-dry": raw_fit})
    uploader = FakeUploader(outcomes={})
    svc = SyncService(
        config=config,
        paths=paths,
        state_store=store,
        harvester=harvester,
        uploader=uploader,
    )

    summary = svc.run_sync(dry_run=True)
    assert summary.dry_run_spoofed == 1
    assert summary.uploaded == 0
    assert uploader.uploaded_paths == []
    assert not store.is_activity_done("mw-dry")


def test_sync_service_trips_circuit_breaker_on_garmin_auth_error(tmp_path: Path) -> None:
    paths = AppPaths.from_home(tmp_path)
    config = AppConfig()
    store = StateStore(paths.db_file)
    raw_fit = build_mywhoosh_fit_bytes()

    harvester = FakeHarvester(
        activities=[_make_activity("mw-1"), _make_activity("mw-2")],
        payloads={"mw-1": raw_fit, "mw-2": raw_fit},
    )
    uploader = FakeUploader(
        outcomes={"mw-1": GarminReauthRequiredError("Token expired")}
    )
    svc = SyncService(
        config=config,
        paths=paths,
        state_store=store,
        harvester=harvester,
        uploader=uploader,
    )

    summary = svc.run_sync()
    assert summary.failed == 1
    assert summary.auth_blocked == "Token expired"
    # Second ride should not even be attempted after auth failure
    assert len(uploader.uploaded_paths) == 1
    assert store.get_garmin_auth_block() == "Token expired"

    # Subsequent sync is blocked before harvesting
    summary_blocked = svc.run_sync()
    assert summary_blocked.auth_blocked == "Token expired"
    assert summary_blocked.discovered == 0


def test_sync_service_handles_mywhoosh_auth_error(tmp_path: Path) -> None:
    paths = AppPaths.from_home(tmp_path)
    config = AppConfig()
    store = StateStore(paths.db_file)

    harvester = FakeHarvester(
        activities=[],
        payloads={},
        auth_error=MyWhooshAuthRequiredError("Approve Device Trust"),
    )
    uploader = FakeUploader(outcomes={})
    svc = SyncService(
        config=config,
        paths=paths,
        state_store=store,
        harvester=harvester,
        uploader=uploader,
    )

    summary = svc.run_sync()
    assert summary.auth_blocked == "Approve Device Trust"
    assert summary.errors == ["Approve Device Trust"]


def test_sync_lock_prevents_concurrent_runs(tmp_path: Path) -> None:
    lock_file = tmp_path / "sync.lock"
    with acquire_sync_lock(lock_file):
        with pytest.raises(SyncLockError):
            with acquire_sync_lock(lock_file):
                pass
    assert not lock_file.exists()


def test_fetch_ride_candidates_detects_existing_garmin_rides_and_selected_upload(tmp_path: Path) -> None:
    paths = AppPaths.from_home(tmp_path)
    config = AppConfig()
    store = StateStore(paths.db_file)
    raw_fit = build_mywhoosh_fit_bytes()

    act_manual = HarvestedActivity(
        activity_id="mw-manual",
        title="Older Manual Ride",
        started_at=datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc),
        distance_km=25.0,
        duration_seconds=2700.0,
        sport_type="cycling",
    )
    act_new = HarvestedActivity(
        activity_id="mw-new",
        title="Today Race",
        started_at=datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc),
        distance_km=40.0,
        duration_seconds=3600.0,
        sport_type="cycling",
    )

    garmin_existing = [
        GarminActivitySummary(
            activity_id="gc-99",
            name="Manual Upload",
            start_time_utc=datetime(2026, 12, 28, 10, 1, tzinfo=timezone.utc),
        )
    ]

    harvester = FakeHarvester(
        activities=[act_new, act_manual],
        payloads={"mw-manual": raw_fit, "mw-new": raw_fit},
    )
    uploader = FakeUploader(
        outcomes={"mw-new": UploadResult(outcome="uploaded", garmin_activity_id="gc-200")},
        recent_garmin=garmin_existing,
    )
    svc = SyncService(
        config=config,
        paths=paths,
        state_store=store,
        harvester=harvester,
        uploader=uploader,
    )

    candidates, warning = svc.fetch_ride_candidates(check_garmin=True)
    assert warning is None
    assert len(candidates) == 2
    assert candidates[0].activity.activity_id == "mw-new"
    assert candidates[0].needs_upload is True
    assert candidates[1].activity.activity_id == "mw-manual"
    assert candidates[1].already_on_garmin is True
    assert candidates[1].needs_upload is False

    progress_events: list[tuple[int, int, str, str]] = []
    summary = svc.process_selected_rides(
        [candidates[0].activity],
        progress_callback=lambda i, t, a, s: progress_events.append((i, t, a.activity_id, s)),
    )
    assert summary.uploaded == 1
    assert len(uploader.uploaded_paths) == 1
    assert progress_events == [(1, 1, "mw-new", "starting"), (1, 1, "mw-new", "ok")]


def test_fetch_ride_candidates_handles_garmin_unauthenticated_gracefully(tmp_path: Path) -> None:
    paths = AppPaths.from_home(tmp_path)
    config = AppConfig()
    store = StateStore(paths.db_file)
    act = _make_activity("mw-1")

    svc = SyncService(
        config=config,
        paths=paths,
        state_store=store,
        harvester=FakeHarvester(activities=[act], payloads={}),
        uploader=FakeUploader(outcomes={}, recent_garmin=GarminReauthRequiredError("Not logged in")),
    )

    candidates, warning = svc.fetch_ride_candidates(check_garmin=True)
    assert len(candidates) == 1
    assert candidates[0].needs_upload is True
    assert warning is not None and "Could not cross-check Garmin Connect" in warning
