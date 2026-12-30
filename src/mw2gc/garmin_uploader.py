"""Garmin Connect authentication and activity upload client (garminconnect v0.3+)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Protocol

from garminconnect import (
    Garmin,
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)


class GarminUploaderError(RuntimeError):
    """Base error for Garmin Connect upload operations."""


class GarminReauthRequiredError(GarminUploaderError):
    """Raised when cached Garmin OAuth tokens are missing or expired."""


class GarminRateLimitError(GarminUploaderError):
    """Raised when Garmin returns 427/429 rate limiting."""


UploadOutcome = Literal["uploaded", "duplicate"]


@dataclass(frozen=True)
class UploadResult:
    """Normalized result of uploading a FIT file to Garmin Connect."""

    outcome: UploadOutcome
    garmin_activity_id: str | None = None
    raw_response: Any = None


@dataclass(frozen=True)
class GarminActivitySummary:
    """Minimal Garmin Connect activity metadata for duplicate detection."""

    activity_id: str
    name: str
    start_time_utc: datetime


class GarminUploader(Protocol):
    """Protocol for Garmin Connect uploaders (enables isolated testing)."""

    def upload_fit(self, fit_path: Path) -> UploadResult:
        """Upload a spoofed .fit file to Garmin Connect."""

    def list_recent_activities(self, limit: int = 50) -> list[GarminActivitySummary]:
        """Return recent activities from Garmin Connect for duplicate checking."""


def _extract_activity_id(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    detailed = payload.get("detailedImportResult")
    if isinstance(detailed, dict):
        successes = detailed.get("successes")
        if isinstance(successes, list) and successes:
            first = successes[0]
            if isinstance(first, dict) and first.get("internalId") is not None:
                return str(first["internalId"])
    if payload.get("activityId") is not None:
        return str(payload["activityId"])
    return None


def _is_duplicate_response_or_error(payload_or_text: Any) -> bool:
    if isinstance(payload_or_text, dict):
        detailed = payload_or_text.get("detailedImportResult")
        if isinstance(detailed, dict):
            failures = detailed.get("failures")
            if isinstance(failures, list):
                for fail in failures:
                    if not isinstance(fail, dict):
                        continue
                    messages = fail.get("messages") or []
                    for item in messages:
                        content = str(item.get("content", "")).lower() if isinstance(item, dict) else str(item).lower()
                        if "duplicate" in content or "already exists" in content:
                            return True
    text = str(payload_or_text).lower()
    return "409" in text or "duplicate" in text or "already exists" in text


class GarminConnectUploader:
    """Garmin Connect uploader backed by garminconnect >= 0.3 (curl_cffi + token caching)."""

    def __init__(self, token_file: Path) -> None:
        self.token_file = token_file

    def has_tokens(self) -> bool:
        """Return True if a cached Garmin token file exists."""
        return self.token_file.is_file()

    def authenticate_interactive(
        self,
        email: str,
        password: str,
        mfa_provider: Callable[[], str],
    ) -> None:
        """Perform interactive SSO login (with MFA support) and save tokens."""
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            api = Garmin(email=email, password=password, prompt_mfa=mfa_provider)
            api.login(tokenstore=str(self.token_file))
        except GarminConnectTooManyRequestsError as exc:
            raise GarminRateLimitError(
                "Garmin SSO rate-limited this IP/account (429). Wait before retrying."
            ) from exc
        except GarminConnectAuthenticationError as exc:
            raise GarminReauthRequiredError(f"Garmin login failed: {exc}") from exc
        except GarminConnectConnectionError as exc:
            raise GarminUploaderError(f"Garmin connection error during login: {exc}") from exc

    def _connect_from_tokens(self) -> Garmin:
        """Connect strictly using cached tokens; never hit SSO login during background sync."""
        if not self.has_tokens():
            raise GarminReauthRequiredError(
                "No Garmin session tokens cached. Run `mw2gc auth garmin` first."
            )
        try:
            api = Garmin(email=None, password=None)
            api.login(tokenstore=str(self.token_file))
            return api
        except GarminConnectTooManyRequestsError as exc:
            raise GarminRateLimitError(
                "Garmin Connect rate-limited token refresh (429)."
            ) from exc
        except GarminConnectAuthenticationError as exc:
            raise GarminReauthRequiredError(
                f"Garmin session expired or invalid; run `mw2gc auth garmin`: {exc}"
            ) from exc
        except GarminConnectConnectionError as exc:
            raise GarminUploaderError(f"Failed to restore Garmin session: {exc}") from exc

    def verify_session(self) -> str:
        """Verify cached tokens by returning the authenticated Garmin display name."""
        api = self._connect_from_tokens()
        try:
            return str(api.get_full_name() or "Authenticated")
        except Exception:
            return "Authenticated"

    def list_recent_activities(self, limit: int = 50) -> list[GarminActivitySummary]:
        """Fetch recent Garmin Connect activities to detect rides already uploaded."""
        api = self._connect_from_tokens()
        try:
            items = api.get_activities(start=0, limit=limit)
        except GarminConnectTooManyRequestsError as exc:
            raise GarminRateLimitError(f"Garmin rate-limited activity fetch: {exc}") from exc
        except GarminConnectAuthenticationError as exc:
            raise GarminReauthRequiredError(
                f"Garmin session expired; please sign in again: {exc}"
            ) from exc
        except GarminConnectConnectionError as exc:
            raise GarminUploaderError(f"Failed to list Garmin activities: {exc}") from exc

        if not isinstance(items, list):
            return []

        summaries: list[GarminActivitySummary] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_time = item.get("startTimeGMT")
            if not raw_time:
                continue
            parsed_dt = _parse_garmin_gmt(str(raw_time))
            if parsed_dt is None:
                continue
            summaries.append(
                GarminActivitySummary(
                    activity_id=str(item.get("activityId", "")),
                    name=str(item.get("activityName") or "Garmin Activity"),
                    start_time_utc=parsed_dt,
                )
            )
        return summaries

    def upload_fit(self, fit_path: Path) -> UploadResult:
        """Upload a .fit file using cached session tokens."""
        if not fit_path.is_file():
            raise FileNotFoundError(f"FIT file not found: {fit_path}")

        api = self._connect_from_tokens()
        try:
            response = api.upload_activity(str(fit_path))
        except GarminConnectTooManyRequestsError as exc:
            raise GarminRateLimitError(f"Garmin upload rate-limited: {exc}") from exc
        except GarminConnectAuthenticationError as exc:
            raise GarminReauthRequiredError(
                f"Garmin session rejected during upload; run `mw2gc auth garmin`: {exc}"
            ) from exc
        except GarminConnectConnectionError as exc:
            if _is_duplicate_response_or_error(exc):
                return UploadResult(outcome="duplicate", raw_response=str(exc))
            raise GarminUploaderError(f"Garmin upload failed: {exc}") from exc

        if _is_duplicate_response_or_error(response):
            return UploadResult(outcome="duplicate", raw_response=response)

        activity_id = _extract_activity_id(response)
        return UploadResult(
            outcome="uploaded",
            garmin_activity_id=activity_id,
            raw_response=response,
        )


def _parse_garmin_gmt(raw_time: str) -> datetime | None:
    text = raw_time.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None
