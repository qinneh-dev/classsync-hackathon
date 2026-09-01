"""
Google Calendar integration.

Writes are the highest-trust action ClassSync takes, so this module reports
outcomes explicitly. It previously returned ``""`` for failure and the string
``"DUPLICATE"`` for a skipped duplicate — and because ``"DUPLICATE"`` is truthy,
callers stored it as though it were a real Google event id. Every write now
returns a ``CalendarWriteResult`` whose status is unambiguous.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, List, Optional, TypeVar
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from backend.config import USER_TIMEZONE
from backend.models.schemas import CalendarWriteStatus, Event, StatusEnum
from backend.services import oauth_service

logger = logging.getLogger(__name__)

T = TypeVar("T")

_service = None
_service_token: str = ""


@dataclass
class CalendarWriteResult:
    """Outcome of attempting to write an event to Google Calendar."""

    status: CalendarWriteStatus
    calendar_event_id: Optional[str] = None
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        """True when the event is on the calendar, whether we just put it there
        or found it already present."""
        return self.status in (CalendarWriteStatus.created, CalendarWriteStatus.duplicate)


def _get_service():
    """Return a cached Calendar client, rebuilt only when credentials change.

    ``build()`` fetches a discovery document, so rebuilding per call is slow.
    """
    global _service, _service_token
    credentials = oauth_service.get_valid_credentials()
    if not credentials:
        return None
    token = credentials.token or ""
    if _service is not None and token == _service_token:
        return _service
    _service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
    _service_token = token
    return _service


def _retry(fn: Callable[[], T], max_attempts: int = 3) -> T:
    """Retry on throttling and transient server errors with exponential backoff."""
    last: Optional[Exception] = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except HttpError as exc:
            status = getattr(exc.resp, "status", 0)
            if status in (429, 500, 502, 503, 504) and attempt < max_attempts - 1:
                wait = 2**attempt
                logger.warning("Calendar API %s, retrying in %ss", status, wait)
                time.sleep(wait)
                last = exc
                continue
            raise
    raise last if last else RuntimeError("retry exhausted")


def _as_local(dt: datetime) -> datetime:
    """Attach the user's timezone to a naive datetime."""
    return dt if dt.tzinfo else dt.replace(tzinfo=ZoneInfo(USER_TIMEZONE))


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def find_conflicts(start: datetime, end: datetime) -> Optional[List[Event]]:  # noqa: D401
    """Return events overlapping the window.

    Returns None when Google is not connected, which is different from an empty
    list. The agent needs to distinguish "no conflicts" from "cannot tell".
    """
    from backend import demo
    if demo.enabled():
        return demo.calendar_conflicts(_as_local(start), _as_local(end))
    service = _get_service()
    if not service:
        return None

    start, end = _as_local(start), _as_local(end)
    try:
        result = _retry(
            lambda: service.events()
            .list(
                calendarId="primary",
                timeMin=start.astimezone(timezone.utc).isoformat(),
                timeMax=end.astimezone(timezone.utc).isoformat(),
                singleEvents=True,
                orderBy="startTime",
                maxResults=20,
            )
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Conflict lookup failed: %s", exc)
        return None

    events = [e for e in (_from_google(i) for i in result.get("items", [])) if e]
    return events


def list_upcoming_events(days: int = 14) -> Optional[List[Event]]:
    """Upcoming events for the next ``days`` days, or None if not connected."""
    from backend import demo
    if demo.enabled():
        return demo.calendar_list(days)
    service = _get_service()
    if not service:
        return None

    now = datetime.now(timezone.utc)
    try:
        result = _retry(
            lambda: service.events()
            .list(
                calendarId="primary",
                timeMin=now.isoformat(),
                timeMax=(now + timedelta(days=days)).isoformat(),
                maxResults=250,
                singleEvents=True,
                orderBy="startTime",
            )
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to list calendar events: %s", exc)
        return None

    events = [e for e in (_from_google(i) for i in result.get("items", [])) if e]
    logger.info("Fetched %d upcoming calendar events", len(events))
    return events


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def create_event(event: Event) -> CalendarWriteResult:
    """Create an event, skipping it when an identical one already exists."""
    from backend import demo
    if demo.enabled():
        existing = demo.calendar_find_duplicate(event.title, _as_local(event.start_time))
        if existing:
            return CalendarWriteResult(
                status=CalendarWriteStatus.duplicate, calendar_event_id=existing
            )
        return CalendarWriteResult(
            status=CalendarWriteStatus.created,
            calendar_event_id=demo.calendar_insert(event),
        )
    service = _get_service()
    if not service:
        return CalendarWriteResult(
            status=CalendarWriteStatus.unauthenticated,
            error="Google Calendar is not connected.",
        )

    existing = _find_duplicate(service, event)
    if existing:
        logger.info("Duplicate of '%s' already on calendar (%s)", event.title, existing)
        return CalendarWriteResult(
            status=CalendarWriteStatus.duplicate, calendar_event_id=existing
        )

    try:
        created = _retry(
            lambda: service.events()
            .insert(calendarId="primary", body=_to_google(event))
            .execute()
        )
    except HttpError as exc:
        logger.error("Calendar insert failed for '%s': %s", event.title, exc)
        return CalendarWriteResult(status=CalendarWriteStatus.failed, error=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.error("Calendar insert failed for '%s': %s", event.title, exc, exc_info=True)
        return CalendarWriteResult(status=CalendarWriteStatus.failed, error=str(exc))

    event_id = created.get("id")
    if not event_id:
        return CalendarWriteResult(
            status=CalendarWriteStatus.failed, error="Google returned no event id."
        )

    logger.info("Created calendar event '%s' -> %s", event.title, event_id)
    return CalendarWriteResult(
        status=CalendarWriteStatus.created, calendar_event_id=event_id
    )


def delete_event(calendar_event_id: str) -> bool:
    """Delete by Google Calendar event id. Already-gone counts as success."""
    from backend import demo
    if demo.enabled():
        return demo.calendar_delete(calendar_event_id)
    service = _get_service()
    if not service:
        return False
    try:
        _retry(
            lambda: service.events()
            .delete(calendarId="primary", eventId=calendar_event_id)
            .execute()
        )
        logger.info("Deleted calendar event %s", calendar_event_id)
        return True
    except HttpError as exc:
        if getattr(exc.resp, "status", 0) in (404, 410):
            return True
        logger.error("Delete failed for %s: %s", calendar_event_id, exc)
        return False
    except Exception as exc:  # noqa: BLE001
        logger.error("Delete failed for %s: %s", calendar_event_id, exc)
        return False


def _find_duplicate(service, event: Event) -> Optional[str]:
    """Return the id of an existing event with the same title on the same day."""
    try:
        day = _as_local(event.start_time)
        day_start = day.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        result = service.events().list(
            calendarId="primary",
            timeMin=day_start.astimezone(timezone.utc).isoformat(),
            timeMax=day_end.astimezone(timezone.utc).isoformat(),
            singleEvents=True,
            maxResults=50,
        ).execute()
        target = event.title.strip().casefold()
        for item in result.get("items", []):
            if item.get("summary", "").strip().casefold() == target:
                return item.get("id")
    except Exception as exc:  # noqa: BLE001
        # A failed duplicate check must not block the write; a duplicate event is
        # a smaller problem than a missing deadline.
        logger.warning("Duplicate check failed, proceeding with insert: %s", exc)
    return None


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------


def _to_google(event: Event) -> dict:
    """Event -> Google Calendar request body."""
    body: dict = {
        "summary": event.title,
        "description": _describe(event),
    }
    if event.location:
        body["location"] = event.location

    start = _as_local(event.start_time)
    if event.all_day:
        end = _as_local(event.end_time) if event.end_time else start + timedelta(days=1)
        body["start"] = {"date": start.strftime("%Y-%m-%d")}
        body["end"] = {"date": end.strftime("%Y-%m-%d")}
    else:
        end = _as_local(event.end_time) if event.end_time else start + timedelta(hours=1)
        body["start"] = {"dateTime": start.isoformat(), "timeZone": USER_TIMEZONE}
        body["end"] = {"dateTime": end.isoformat(), "timeZone": USER_TIMEZONE}

    # Deadlines are useless without warning. Two reminders, a day and an hour out.
    body["reminders"] = {
        "useDefault": False,
        "overrides": [
            {"method": "popup", "minutes": 24 * 60},
            {"method": "popup", "minutes": 60},
        ],
    }
    return body


def _describe(event: Event) -> str:
    """Build a description that makes the provenance obvious in Google Calendar."""
    parts = []
    if event.description:
        parts.append(event.description)
    if event.reasoning:
        parts.append(f"Why ClassSync added this: {event.reasoning}")
    parts.append("Added automatically by ClassSync from your university email.")
    return "\n\n".join(parts)


def _from_google(item: dict) -> Optional[Event]:
    """Google Calendar event -> Event.

    The Google id lands in ``calendar_event_id``, not ``id``. Conflating the two
    is what previously made calendar entries unreconcilable with stored events.
    """
    try:
        start, end = item.get("start", {}), item.get("end", {})
        all_day = "date" in start
        if all_day:
            tz = ZoneInfo(USER_TIMEZONE)
            start_dt = datetime.strptime(start["date"], "%Y-%m-%d").replace(tzinfo=tz)
            end_dt = (
                datetime.strptime(end["date"], "%Y-%m-%d").replace(tzinfo=tz)
                if end.get("date")
                else None
            )
        else:
            start_dt = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00"))
            end_dt = (
                datetime.fromisoformat(end["dateTime"].replace("Z", "+00:00"))
                if end.get("dateTime")
                else None
            )

        google_id = item.get("id", "")
        return Event(
            id=f"gcal:{google_id}",
            calendar_event_id=google_id,
            email_id="",
            title=item.get("summary") or "(No title)",
            event_type="calendar",
            start_time=start_dt,
            end_time=end_dt,
            description=item.get("description") or None,
            location=item.get("location") or None,
            all_day=all_day,
            status=StatusEnum.auto_added,
            created_at=datetime.now(timezone.utc),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not parse calendar event %s: %s", item.get("id"), exc)
        return None
