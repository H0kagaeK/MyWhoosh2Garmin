"""MyWhoosh Cloud API harvester wrapping mywhoosh-api-client."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from mywhoosh_api_client import (
    Activity,
    AuthenticationError,
    Client,
    DeviceTrustError,
    FileSessionStore,
    MyWhooshError,
    RateLimitError,
)


class MyWhooshHarvesterError(RuntimeError):
    """Base error for MyWhoosh harvesting failures."""


class MyWhooshAuthRequiredError(MyWhooshHarvesterError):
    """Raised when interactive MyWhoosh authentication or Device Trust approval is needed."""


@dataclass(frozen=True)
class HarvestedActivity:
    """Normalized activity metadata returned by the MyWhoosh client."""

    activity_id: str
    title: str
    started_at: datetime
    distance_km: float | None
    duration_seconds: float | None
    sport_type: str | None
    avg_power_watts: float | None = None
    avg_heart_rate_bpm: float | None = None
    raw_activity: Activity | None = None


class MyWhooshHarvester(Protocol):
    """Protocol for MyWhoosh activity harvesting (enables clean test fakes)."""

    def list_recent_activities(self, lookback_days: int, limit: int | None = None) -> list[HarvestedActivity]:
        """Return recent activities sorted newest-first."""

    def download_fit_bytes(self, activity: HarvestedActivity) -> bytes:
        """Download the raw .fit bytes for an activity."""


class CloudMyWhooshHarvester:
    """Cloud API client backed by mywhoosh-api-client and persistent FileSessionStore."""

    def __init__(
        self,
        session_file: Path,
        username: str | None = None,
        password: str | None = None,
        device_name: str = "mw2gc-windows",
    ) -> None:
        self.session_file = session_file
        self.username = username
        self.password = password
        self.device_name = device_name

    def _build_client(self, *, allow_credentials: bool) -> Client:
        self.session_file.parent.mkdir(parents=True, exist_ok=True)
        store = FileSessionStore(self.session_file)
        return Client(
            session_store=store,
            device_name=self.device_name,
            username=self.username if allow_credentials else None,
            password=self.password if allow_credentials else None,
        )

    def authenticate_interactive(self, username: str, password: str) -> None:
        """Perform an interactive login and persist session tokens.

        On a brand-new device_name, MyWhoosh triggers a DeviceTrustError and sends
        a verification link to the account's email address.
        """
        try:
            with self._build_client(allow_credentials=False) as client:
                client.login(username, password)
        except DeviceTrustError as exc:
            raise MyWhooshAuthRequiredError(
                "MyWhoosh requires Device Trust verification. Check your email, "
                "approve this device, and then run `mw2gc auth mywhoosh` again."
            ) from exc
        except (AuthenticationError, RateLimitError, MyWhooshError) as exc:
            raise MyWhooshHarvesterError(f"MyWhoosh login failed: {exc}") from exc

    def _ensure_authenticated(self, client: Client) -> None:
        if client.has_access_token():
            return
        if self.username and self.password:
            try:
                client.login(self.username, self.password)
                return
            except DeviceTrustError as exc:
                raise MyWhooshAuthRequiredError(
                    "MyWhoosh requires Device Trust approval via email. "
                    "Approve the email link and run `mw2gc auth mywhoosh`."
                ) from exc
            except AuthenticationError as exc:
                raise MyWhooshAuthRequiredError(
                    f"MyWhoosh authentication failed: {exc}"
                ) from exc
        raise MyWhooshAuthRequiredError(
            "No MyWhoosh session found. Run `mw2gc auth mywhoosh` first."
        )

    def list_recent_activities(
        self, lookback_days: int, limit: int | None = None
    ) -> list[HarvestedActivity]:
        """Fetch activities since `now - lookback_days`."""
        since = datetime.now(timezone.utc) - timedelta(days=lookback_days)
        results: list[HarvestedActivity] = []
        try:
            with self._build_client(allow_credentials=True) as client:
                self._ensure_authenticated(client)
                for activity in client.iter_activities(since=since):
                    started = activity.started_at or activity.created_at or datetime.now(timezone.utc)
                    duration_sec = (
                        activity.duration.total_seconds()
                        if getattr(activity, "duration", None) is not None
                        else None
                    )
                    sport_val = getattr(activity.sport_type, "value", activity.sport_type)
                    results.append(
                        HarvestedActivity(
                            activity_id=str(activity.id),
                            title=activity.title or f"MyWhoosh Ride {activity.id}",
                            started_at=started,
                            distance_km=activity.distance_km,
                            duration_seconds=duration_sec,
                            sport_type=str(sport_val) if sport_val is not None else None,
                            avg_power_watts=getattr(activity, "average_power_watts", None),
                            avg_heart_rate_bpm=getattr(activity, "average_heart_rate_bpm", None),
                            raw_activity=activity,
                        )
                    )
                    if limit is not None and len(results) >= limit:
                        break
        except MyWhooshAuthRequiredError:
            raise
        except DeviceTrustError as exc:
            raise MyWhooshAuthRequiredError(
                "MyWhoosh Device Trust approval required. Check your email and re-run `mw2gc auth mywhoosh`."
            ) from exc
        except AuthenticationError as exc:
            raise MyWhooshAuthRequiredError(
                f"MyWhoosh session expired or rejected: {exc}"
            ) from exc
        except MyWhooshError as exc:
            raise MyWhooshHarvesterError(f"Failed to list MyWhoosh activities: {exc}") from exc

        results.sort(key=lambda item: item.started_at, reverse=True)
        return results

    def download_fit_bytes(self, activity: HarvestedActivity) -> bytes:
        """Download raw .fit binary bytes for a single activity."""
        try:
            with self._build_client(allow_credentials=True) as client:
                self._ensure_authenticated(client)
                target: Activity | str = activity.raw_activity or activity.activity_id
                data = client.download_fit(target)
                if not data:
                    raise MyWhooshHarvesterError(
                        f"Downloaded empty FIT payload for activity {activity.activity_id}"
                    )
                return data
        except MyWhooshAuthRequiredError:
            raise
        except MyWhooshError as exc:
            raise MyWhooshHarvesterError(
                f"Failed to download FIT for activity {activity.activity_id}: {exc}"
            ) from exc
