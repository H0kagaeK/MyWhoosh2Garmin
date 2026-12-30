"""SQLite state store for idempotent activity syncing and circuit-breaker state."""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

ActivityStatus = Literal["pending", "dry_run", "uploaded", "duplicate", "failed"]


@dataclass(frozen=True)
class ActivityRecord:
    """Persisted sync state for a single MyWhoosh activity."""

    mywhoosh_id: str
    title: str
    started_at: str
    status: ActivityStatus
    raw_fit_path: str | None
    spoofed_fit_path: str | None
    raw_fit_sha256: str | None
    garmin_activity_id: str | None
    error_message: str | None
    attempts: int
    updated_at: str


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class StateStore:
    """SQLite persistence layer under %LOCALAPPDATA%\\mw2gc\\state.db."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS activities (
                    mywhoosh_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    raw_fit_path TEXT,
                    spoofed_fit_path TEXT,
                    raw_fit_sha256 TEXT,
                    garmin_activity_id TEXT,
                    error_message TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sync_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                """
            )

    def get_activity(self, mywhoosh_id: str) -> ActivityRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM activities WHERE mywhoosh_id = ?",
                (mywhoosh_id,),
            ).fetchone()
        if row is None:
            return None
        return ActivityRecord(
            mywhoosh_id=row["mywhoosh_id"],
            title=row["title"],
            started_at=row["started_at"],
            status=row["status"],
            raw_fit_path=row["raw_fit_path"],
            spoofed_fit_path=row["spoofed_fit_path"],
            raw_fit_sha256=row["raw_fit_sha256"],
            garmin_activity_id=row["garmin_activity_id"],
            error_message=row["error_message"],
            attempts=int(row["attempts"]),
            updated_at=row["updated_at"],
        )

    def is_activity_done(self, mywhoosh_id: str) -> bool:
        record = self.get_activity(mywhoosh_id)
        return record is not None and record.status in ("uploaded", "duplicate")

    def upsert_activity(
        self,
        *,
        mywhoosh_id: str,
        title: str,
        started_at: str,
        status: ActivityStatus,
        raw_fit_path: str | None = None,
        spoofed_fit_path: str | None = None,
        raw_fit_sha256: str | None = None,
        garmin_activity_id: str | None = None,
        error_message: str | None = None,
        increment_attempts: bool = True,
    ) -> None:
        existing = self.get_activity(mywhoosh_id)
        attempts = (existing.attempts if existing else 0) + (1 if increment_attempts else 0)
        now_iso = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO activities (
                    mywhoosh_id, title, started_at, status,
                    raw_fit_path, spoofed_fit_path, raw_fit_sha256,
                    garmin_activity_id, error_message, attempts, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(mywhoosh_id) DO UPDATE SET
                    title = excluded.title,
                    started_at = excluded.started_at,
                    status = excluded.status,
                    raw_fit_path = COALESCE(excluded.raw_fit_path, activities.raw_fit_path),
                    spoofed_fit_path = COALESCE(excluded.spoofed_fit_path, activities.spoofed_fit_path),
                    raw_fit_sha256 = COALESCE(excluded.raw_fit_sha256, activities.raw_fit_sha256),
                    garmin_activity_id = COALESCE(excluded.garmin_activity_id, activities.garmin_activity_id),
                    error_message = excluded.error_message,
                    attempts = excluded.attempts,
                    updated_at = excluded.updated_at
                """,
                (
                    mywhoosh_id,
                    title,
                    started_at,
                    status,
                    raw_fit_path,
                    spoofed_fit_path,
                    raw_fit_sha256,
                    garmin_activity_id,
                    error_message,
                    attempts,
                    now_iso,
                ),
            )

    def list_recent_activities(self, limit: int = 20) -> list[ActivityRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM activities ORDER BY started_at DESC, updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            ActivityRecord(
                mywhoosh_id=row["mywhoosh_id"],
                title=row["title"],
                started_at=row["started_at"],
                status=row["status"],
                raw_fit_path=row["raw_fit_path"],
                spoofed_fit_path=row["spoofed_fit_path"],
                raw_fit_sha256=row["raw_fit_sha256"],
                garmin_activity_id=row["garmin_activity_id"],
                error_message=row["error_message"],
                attempts=int(row["attempts"]),
                updated_at=row["updated_at"],
            )
            for row in rows
        ]

    def set_meta(self, key: str, value: str | None) -> None:
        with self._connect() as conn:
            if value is None:
                conn.execute("DELETE FROM sync_meta WHERE key = ?", (key,))
            else:
                conn.execute(
                    """
                    INSERT INTO sync_meta (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, value),
                )

    def get_meta(self, key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM sync_meta WHERE key = ?",
                (key,),
            ).fetchone()
        return str(row["value"]) if row is not None and row["value"] is not None else None

    def get_garmin_auth_block(self) -> str | None:
        return self.get_meta("garmin_auth_blocked_reason")

    def set_garmin_auth_block(self, reason: str | None) -> None:
        self.set_meta("garmin_auth_blocked_reason", reason)

    def record_last_sync(self) -> None:
        self.set_meta("last_sync_at", _utc_now_iso())

    def get_last_sync(self) -> str | None:
        return self.get_meta("last_sync_at")

    def record_last_opened(self) -> None:
        self.set_meta("last_opened_at", _utc_now_iso())

    def get_last_opened(self) -> str | None:
        return self.get_meta("last_opened_at")

    def compute_suggested_lookback_days(
        self,
        default_days: int = 7,
        *,
        now: datetime | None = None,
    ) -> tuple[int, int | None, str | None]:
        """Return (suggested_lookback_days, elapsed_days, reference_iso) since last sync or open."""
        reference_iso = self.get_last_sync() or self.get_last_opened()
        if not reference_iso:
            return max(1, min(365, default_days)), None, None
        try:
            ref_dt = datetime.fromisoformat(reference_iso)
            if ref_dt.tzinfo is None:
                ref_dt = ref_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return max(1, min(365, default_days)), None, None

        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        delta_seconds = max(0.0, (current - ref_dt).total_seconds())
        elapsed_days = int(delta_seconds // 86400)
        # Add a +1 day buffer (minimum 2 days if synced earlier today) so timezone boundaries aren't missed.
        suggested = max(2, math.ceil(delta_seconds / 86400.0) + 1)
        return min(365, suggested), elapsed_days, reference_iso
