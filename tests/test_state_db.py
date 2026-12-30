"""Tests for SQLite StateStore persistence and circuit breaker."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from mw2gc.state_db import StateStore


def test_state_store_idempotency_and_attempts(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.db")
    assert not store.is_activity_done("act-1")

    store.upsert_activity(
        mywhoosh_id="act-1",
        title="Hudayriyat Loop",
        started_at="2026-12-30T10:00:00+00:00",
        status="failed",
        error_message="network timeout",
    )
    rec1 = store.get_activity("act-1")
    assert rec1 is not None
    assert rec1.attempts == 1
    assert not store.is_activity_done("act-1")

    store.upsert_activity(
        mywhoosh_id="act-1",
        title="Hudayriyat Loop",
        started_at="2026-12-30T10:00:00+00:00",
        status="uploaded",
        garmin_activity_id="987654321",
        error_message=None,
    )
    rec2 = store.get_activity("act-1")
    assert rec2 is not None
    assert rec2.attempts == 2
    assert rec2.garmin_activity_id == "987654321"
    assert store.is_activity_done("act-1")


def test_state_store_circuit_breaker_and_listing(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.db")
    assert store.get_garmin_auth_block() is None

    store.set_garmin_auth_block("Token expired")
    assert store.get_garmin_auth_block() == "Token expired"

    store.set_garmin_auth_block(None)
    assert store.get_garmin_auth_block() is None

    store.upsert_activity(
        mywhoosh_id="a1",
        title="Ride 1",
        started_at="2026-12-29T09:00:00+00:00",
        status="duplicate",
    )
    store.upsert_activity(
        mywhoosh_id="a2",
        title="Ride 2",
        started_at="2026-12-30T09:00:00+00:00",
        status="uploaded",
    )
    recent = store.list_recent_activities(limit=10)
    assert [r.mywhoosh_id for r in recent] == ["a2", "a1"]


def test_compute_suggested_lookback_days(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.db")
    now = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)

    # Never synced or opened -> default
    suggested, elapsed, ref = store.compute_suggested_lookback_days(7, now=now)
    assert suggested == 7
    assert elapsed is None
    assert ref is None

    # 5 days ago -> suggests 6 days
    five_days_ago = (now - timedelta(days=5)).isoformat()
    store.set_meta("last_sync_at", five_days_ago)
    suggested5, elapsed5, _ = store.compute_suggested_lookback_days(7, now=now)
    assert elapsed5 == 5
    assert suggested5 == 6

    # 55 days ago -> suggests 56 days
    fifty_five_days_ago = (now - timedelta(days=55)).isoformat()
    store.set_meta("last_sync_at", fifty_five_days_ago)
    suggested55, elapsed55, _ = store.compute_suggested_lookback_days(7, now=now)
    assert elapsed55 == 55
    assert suggested55 == 56
