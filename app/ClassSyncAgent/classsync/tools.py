"""
Tools the ClassSync agent calls on its own initiative.

Only tools that are self-contained live here, so they work identically in the
deployed AgentCore Runtime and in the local backend. Tools that need the
student's Google grant (calendar conflict checking) are added by the backend at
runtime; the cloud agent never receives Google credentials.

The model decides whether and when to call these by reading the docstrings and
type hints, so both are part of the interface, not commentary.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from strands import tool

logger = logging.getLogger(__name__)

USER_TIMEZONE = os.environ.get("CLASSSYNC_TIMEZONE", "Asia/Riyadh")
"""Defaults to Riyadh: this is built for Saudi universities."""

_DATA_DIR = Path(__file__).parent / "data"

# Tool-call trail for the current classification. The UI renders this, which is
# what turns "the agent reasoned" from a claim into something observable.
_trace: list[dict[str, Any]] = []


def reset_trace() -> None:
    _trace.clear()


def get_trace() -> list[dict[str, Any]]:
    return list(_trace)


def record(tool_name: str, detail: str) -> None:
    _trace.append(
        {
            "tool": tool_name,
            "detail": detail,
            "at": datetime.now(ZoneInfo(USER_TIMEZONE)).isoformat(),
        }
    )


@tool
def get_current_datetime() -> dict:
    """Get the current date and time in the student's local timezone.

    Call this FIRST whenever an email mentions a relative date such as
    "next Thursday", "this Friday", "tomorrow", or "due midnight". You cannot
    resolve those references correctly without it, and guessing produces a
    deadline on the wrong day.

    Returns:
        Local date and time, timezone name, UTC offset, today's weekday, and the
        resolved date of each of the next seven weekdays by name.
    """
    now = datetime.now(ZoneInfo(USER_TIMEZONE))

    # First occurrence wins, so "Thursday" resolves to the *next* Thursday
    # rather than one in the past.
    upcoming: dict[str, str] = {}
    for offset in range(1, 15):
        day = now + timedelta(days=offset)
        upcoming.setdefault(day.strftime("%A").lower(), day.strftime("%Y-%m-%d"))

    result = {
        "local_datetime": now.isoformat(),
        "local_date": now.strftime("%Y-%m-%d"),
        "local_time": now.strftime("%H:%M"),
        "timezone": USER_TIMEZONE,
        "utc_offset": now.strftime("%z"),
        "weekday": now.strftime("%A"),
        "upcoming_weekdays": upcoming,
        "note": (
            "These values are local to the timezone above. Emit due_date in this "
            "same local timezone; do not convert to UTC."
        ),
    }
    record("get_current_datetime", f"{result['local_date']} ({result['weekday']}) {USER_TIMEZONE}")
    return result


def _matches(entry: dict, query: str) -> bool:
    """Loosely match a query against an academic-calendar entry.

    Students write "finals week", not "Final examination period", so exact
    substring matching on the official name is too brittle to be useful. Entries
    carry explicit aliases, and matching is token-prefix based in both directions
    so "finals" finds "final".
    """
    blob = " ".join(
        part
        for part in [
            entry.get("name", ""),
            entry.get("name_ar", ""),
            entry.get("category", ""),
            entry.get("notes", ""),
            *entry.get("aliases", []),
        ]
        if part
    ).lower()

    if query in blob:
        return True

    tokens = [t for t in blob.replace("/", " ").split() if len(t) > 2]
    for token in query.replace("/", " ").split():
        if any(t.startswith(token) or token.startswith(t) for t in tokens):
            return True
    return False


@tool
def lookup_academic_calendar(term_query: str = "") -> dict:
    """Look up official university term dates: add/drop, withdrawal, finals, holidays.

    Use this when an email refers to an institutional deadline without giving an
    explicit date, for example "before the add/drop deadline", "during finals
    week", or "after the withdrawal period". It resolves those phrases to real
    dates. Also worth calling to check whether a candidate date falls on a
    university holiday or inside the finals period.

    Args:
        term_query: Optional filter such as "finals", "add/drop", or "holiday".
            Arabic terms work too. Leave empty for the full term calendar.

    Returns:
        The institution, term name, and matching key dates.
    """
    try:
        data = json.loads((_DATA_DIR / "academic_calendar.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Academic calendar unavailable: %s", exc)
        record("lookup_academic_calendar", "data unavailable")
        return {"error": "Academic calendar data is unavailable.", "key_dates": []}

    dates = data.get("key_dates", [])
    query = term_query.strip().lower()
    if query:
        dates = [d for d in dates if _matches(d, query)]

    record("lookup_academic_calendar", f"'{term_query or 'all'}' matched {len(dates)} date(s)")
    return {
        "institution": data.get("institution"),
        "term": data.get("term"),
        "timezone": data.get("timezone", USER_TIMEZONE),
        "key_dates": dates,
    }


CORE_TOOLS = [get_current_datetime, lookup_academic_calendar]
"""Tools available everywhere, including the deployed runtime."""
