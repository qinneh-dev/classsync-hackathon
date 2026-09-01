"""
Tool belt for the locally-run agent.

The core tools (date resolution, academic calendar) are shared with the deployed
runtime via ``classsync.tools``. This module adds the two tools that need the
student's Google grant or their local history, which is precisely why they are
not in the cloud bundle:

* ``check_calendar_conflicts`` needs Google Calendar access.
* ``recall_user_preferences`` needs the local rejection history.

The deployed agent receives preferences in its request payload instead, so the
cloud never holds Google credentials.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from strands import tool

from classsync.tools import (
    CORE_TOOLS,
    USER_TIMEZONE,
    get_current_datetime,
    get_trace,
    lookup_academic_calendar,
    record,
    reset_trace,
)

logger = logging.getLogger(__name__)


@tool
def check_calendar_conflicts(start_iso: str, end_iso: str = "") -> dict:
    """Check whether the student already has something scheduled in a time range.

    Call this once you have a candidate date, before concluding an event should be
    added. Mention any collision in your reasoning: a deadline landing during an
    exam the student already has is worth telling them about.

    Args:
        start_iso: Range start, ISO 8601, local time.
        end_iso: Range end, ISO 8601. Defaults to one hour after start.

    Returns:
        Whether Google is connected, how many conflicts exist, and a summary of
        each. ``authenticated: false`` means conflicts are unknown, which is not
        the same as there being none.
    """
    from backend.services import calendar_service

    try:
        start = datetime.fromisoformat(start_iso)
    except ValueError:
        record("check_calendar_conflicts", f"invalid start '{start_iso}'")
        return {"error": f"Could not parse start_iso '{start_iso}'. Use ISO 8601."}

    if start.tzinfo is None:
        start = start.replace(tzinfo=ZoneInfo(USER_TIMEZONE))

    end = start + timedelta(hours=1)
    if end_iso:
        try:
            parsed = datetime.fromisoformat(end_iso)
            end = parsed if parsed.tzinfo else parsed.replace(tzinfo=ZoneInfo(USER_TIMEZONE))
        except ValueError:
            pass

    conflicts = calendar_service.find_conflicts(start, end)
    if conflicts is None:
        record("check_calendar_conflicts", "not connected to Google")
        return {
            "authenticated": False,
            "conflict_count": 0,
            "conflicts": [],
            "note": "Google Calendar is not connected, so conflicts are unknown.",
        }

    summaries = [
        {"title": c.title, "start": c.start_time.isoformat(), "all_day": c.all_day}
        for c in conflicts
    ]
    record(
        "check_calendar_conflicts",
        f"{len(summaries)} conflict(s) around {start.strftime('%Y-%m-%d %H:%M')}",
    )
    return {
        "authenticated": True,
        "conflict_count": len(summaries),
        "conflicts": summaries,
    }


@tool
def recall_user_preferences() -> dict:
    """Recall what this student has previously approved or dismissed.

    Call this before choosing between auto-adding and suggesting. If the student
    has dismissed this kind of event more than once, classify it as irrelevant and
    say that this is why — repeatedly proposing something already refused is how
    an assistant becomes noise.

    Returns:
        Approval counts by event type, event types dismissed more than once, and
        a short guidance sentence.
    """
    from backend.storage import state_store

    prefs = state_store.get_preferences()
    record(
        "recall_user_preferences",
        f"{len(prefs.get('rejected_types', []))} dismissed type(s) on record",
    )
    return prefs


LOCAL_TOOLS = [*CORE_TOOLS, check_calendar_conflicts, recall_user_preferences]
"""Everything the locally-run agent can call."""

__all__ = [
    "LOCAL_TOOLS",
    "CORE_TOOLS",
    "USER_TIMEZONE",
    "check_calendar_conflicts",
    "get_current_datetime",
    "get_trace",
    "lookup_academic_calendar",
    "recall_user_preferences",
    "record",
    "reset_trace",
]
