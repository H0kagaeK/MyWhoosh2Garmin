"""Tests for PySide6 GUI, StartupSyncDialog, and UploadSummaryDialog."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from mw2gc.config import AppPaths
from mw2gc.gui import (
    WARM_GREEN_QSS,
    MainWindow,
    StartupSyncDialog,
    UploadSummaryDialog,
    format_duration,
    format_telemetry,
    resolve_asset_path,
)
from mw2gc.mywhoosh_client import HarvestedActivity
from mw2gc.sync_service import RideCandidate, RideProcessResult, SyncSummary


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    app.setStyleSheet(WARM_GREEN_QSS)
    return app


def test_gui_formatters() -> None:
    assert format_duration(None) == "-"
    assert format_duration(125) == "2:05"
    assert format_duration(3723) == "1:02:03"
    assert format_telemetry(215.4, 148.6) == "215 W • 149 bpm"
    assert format_telemetry(None, None) == "- W • - bpm"


def test_main_window_filtering_toggling_and_drawer(qt_app: QApplication, tmp_path: Path) -> None:
    paths = AppPaths.from_home(tmp_path)
    win = MainWindow(paths=paths, show_startup_prompt=False)
    try:
        assert resolve_asset_path("logo.png") is not None
        assert resolve_asset_path("logo.ico") is not None
        assert not win.windowIcon().isNull()

        # Without cached sessions, Accounts drawer starts open; lookback stepper lives on main toolbar
        assert not win.accounts_card.isHidden()
        win.settings_toggle_btn.click()
        assert win.accounts_card.isHidden()
        assert not win.lookback_stepper.isHidden()
        win.lookback_stepper.plus_btn.click()
        assert win.lookback_spin.value() == 8

        c_pending = RideCandidate(
            activity=HarvestedActivity(
                activity_id="r1",
                title="Tempo Ride",
                started_at=datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc),
                distance_km=30.0,
                duration_seconds=3600.0,
                sport_type="cycling",
                avg_power_watts=210.0,
                avg_heart_rate_bpm=145.0,
            ),
            local_status=None,
            already_on_garmin=False,
        )
        c_done = RideCandidate(
            activity=HarvestedActivity(
                activity_id="r2",
                title="Old Ride",
                started_at=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc),
                distance_km=20.0,
                duration_seconds=1800.0,
                sport_type="cycling",
            ),
            local_status="uploaded",
            already_on_garmin=True,
        )
        win._candidates = [c_pending, c_done]
        win._selected_ids = {"r1"}
        win._refresh_table()

        assert win.table.rowCount() == 1
        assert win.table.item(0, 0).text() == "✓"

        win._toggle_row_id("r1")
        assert win.table.item(0, 0).text() == ""

        win.show_uploaded_chk.setChecked(True)
        assert win.table.rowCount() == 2
    finally:
        win.close()


def test_startup_sync_and_upload_summary_dialogs(qt_app: QApplication, tmp_path: Path) -> None:
    paths = AppPaths.from_home(tmp_path)
    win = MainWindow(paths=paths, show_startup_prompt=False)
    try:
        startup = StartupSyncDialog(
            win,
            suggested_days=6,
            elapsed_days=5,
            reference_iso="2026-12-25T14:00:00+00:00",
            device_name="Garmin Vivoactive 5",
        )
        assert "Garmin Vivoactive 5" in startup.auto_upload_chk.text()

        assert win.custom_id_edit.isHidden()
        win.preset_combo.setCurrentText("Custom Garmin Product ID")
        assert not win.custom_id_edit.isHidden()
        assert startup.days_spin.value() == 6
        startup.days_stepper.plus_btn.click()
        assert startup.days_spin.value() == 7
        startup.days_stepper.minus_btn.click()
        assert startup.days_spin.value() == 6
        startup.days_spin.setValue(5)
        startup.auto_upload_chk.setChecked(True)
        startup._on_accept()
        assert startup.chosen_days == 5
        assert startup.auto_upload is True

        summary = SyncSummary(
            discovered=2,
            uploaded=1,
            duplicates=1,
            failed=0,
            spoofed_device_name="Garmin Edge 1040",
            items=[
                RideProcessResult(
                    activity_id="1",
                    title="Hudayriyat Tempo",
                    distance_km=35.4,
                    duration_seconds=3600.0,
                    avg_power_watts=225.0,
                    avg_heart_rate_bpm=152.0,
                    outcome="uploaded",
                    garmin_activity_id="123456789",
                ),
                RideProcessResult(
                    activity_id="2",
                    title="Recovery Spin",
                    distance_km=15.0,
                    duration_seconds=1800.0,
                    avg_power_watts=140.0,
                    avg_heart_rate_bpm=118.0,
                    outcome="duplicate",
                ),
            ],
        )
        popup = UploadSummaryDialog(
            win,
            summary=summary,
            dry_run=False,
            staging_dir=paths.spoofed_staging_dir,
        )
        assert "Successful" in popup.heading_lbl.text()
        assert summary.total_distance_km == pytest.approx(35.4)
        popup.close()
    finally:
        win.close()
