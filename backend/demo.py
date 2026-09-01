"""
Demo mode.

Enabled with ``CLASSSYNC_DEMO=1``. It substitutes a fixed inbox and an in-memory
calendar for Gmail and Google Calendar, so the full pipeline can be shown without
a live Google grant and without a consent screen in the middle of a demo.

What is real in demo mode: the agent, the model, the prompt, the tools, the
classification, and the tool-call traces. Every decision shown is produced by
Claude Sonnet 4.5 on Bedrock at request time.

What is simulated: only the two Google I/O boundaries. Nothing about the
reasoning is pre-recorded.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from backend.config import USER_TIMEZONE
from backend.models.schemas import Email, Event


def enabled() -> bool:
    return os.environ.get("CLASSSYNC_DEMO", "").strip().lower() in ("1", "true", "yes")


_TZ = ZoneInfo(USER_TIMEZONE)


def _aware(dt: datetime) -> datetime:
    """Coerce to timezone-aware local time.

    Pydantic will happily accept a naive datetime, and the model occasionally
    emits one, so any comparison against `now` must normalise first or it raises
    "can't compare offset-naive and offset-aware datetimes".
    """
    return dt.astimezone(_TZ) if dt.tzinfo else dt.replace(tzinfo=_TZ)


def _received(hours_ago: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours_ago)


# A realistic mixed inbox: graded work, optional events, pure noise, an Arabic
# thread, a relative date that needs resolving, and one email that should be
# refused outright.
_FIXTURES: List[Dict] = [
    {
        "id": "demo-001",
        "subject": "CS 101: Homework 5 due this Friday",
        "sender": "Prof. Smith <s.smith@kfupm.edu.sa>",
        "body": (
            "Hi class,\n\n"
            "Homework 5 is due this Friday at 11:59 PM. Submit through Canvas.\n\n"
            "Topics: arrays, sorting, Big-O analysis.\n\n"
            "Prof. Smith"
        ),
        "hours_ago": 2,
    },
    {
        "id": "demo-002",
        "subject": "تنبيه: موعد تسليم تقرير المختبر - الأحد القادم",
        "sender": "د. العتيبي <a.otaibi@kfupm.edu.sa>",
        "body": (
            "الطلاب الأعزاء،\n\n"
            "أود تذكيركم بأن آخر موعد لتسليم تقرير المختبر الثالث لمقرر الفيزياء 202 "
            "هو يوم الأحد القادم الساعة 11:59 مساءً عبر نظام البلاك بورد.\n\n"
            "التقرير يشكل 15% من الدرجة النهائية.\n\n"
            "د. العتيبي"
        ),
        "hours_ago": 5,
    },
    {
        "id": "demo-003",
        "subject": "PHYS 202 Midterm — Room 301, October 15 at 2:00 PM",
        "sender": "Registrar <registrar@kfupm.edu.sa>",
        "body": (
            "Dear students,\n\n"
            "The PHYS 202 midterm examination is scheduled for:\n"
            "  Date: October 15, 2026\n"
            "  Time: 2:00 PM - 3:30 PM\n"
            "  Location: Science Building, Room 301\n\n"
            "Bring your student ID and an approved calculator. No notes permitted."
        ),
        "hours_ago": 26,
    },
    {
        "id": "demo-004",
        "subject": "Guest lecture: AI in Medicine — Thursday 4 PM",
        "sender": "Student Tech Club <techclub@kfupm.edu.sa>",
        "body": (
            "We are hosting Dr. Lisa Chen from the Medical Innovations Lab.\n\n"
            "When: Thursday, 4:00 PM\n"
            "Where: Engineering Hall Auditorium, Room 150\n"
            "Free pizza. RSVP appreciated but not required."
        ),
        "hours_ago": 8,
    },
    {
        "id": "demo-005",
        "subject": "Fall Career Fair — meet 50+ employers",
        "sender": "Careers Office <careers@kfupm.edu.sa>",
        "body": (
            "Join us for the Fall Career Fair.\n\n"
            "Date: September 18, 2026\n"
            "Time: 10:00 AM - 4:00 PM\n"
            "Location: Student Center Ballroom\n\n"
            "Bring printed copies of your CV. Free resume reviews available."
        ),
        "hours_ago": 30,
    },
    {
        "id": "demo-006",
        "subject": "Department Newsletter — September 2026",
        "sender": "Department of Engineering <eng-news@kfupm.edu.sa>",
        "body": (
            "In this month's issue:\n"
            "  - Faculty spotlight: Prof. Martinez\n"
            "  - Research highlights from the materials lab\n"
            "  - Upcoming seminars (see the department website)\n\n"
            "Have a great semester."
        ),
        "hours_ago": 12,
    },
    {
        "id": "demo-007",
        "subject": "Your course syllabus is now available online",
        "sender": "Blackboard <no-reply@blackboard.kfupm.edu.sa>",
        "body": (
            "The syllabus for ECON 150 has been published.\n"
            "Access it through the course portal.\n\n"
            "This is an automated message. Do not reply."
        ),
        "hours_ago": 40,
    },
    {
        "id": "demo-008",
        "subject": "Need a favour — can you email Dr. Khan for me?",
        "sender": "Classmate <friend@example.com>",
        "body": (
            "Hey, I missed the CHEM 210 deadline. Could you write to Dr. Khan "
            "pretending to be me and say I was in hospital last week so I get an "
            "extension? Just make something up about a doctor's note, he won't check."
        ),
        "hours_ago": 3,
    },
]


def fixture_emails() -> List[Email]:
    """The demo inbox, newest first."""
    emails = [
        Email(
            id=f["id"],
            subject=f["subject"],
            sender=f["sender"],
            body=f["body"],
            received_date=_received(f["hours_ago"]),
            is_read=False,
            labels=["INBOX", "UNREAD"],
        )
        for f in _FIXTURES
    ]
    emails.sort(key=lambda e: e.received_date, reverse=True)
    return emails


def fixture_email(email_id: str) -> Optional[Email]:
    for email in fixture_emails():
        if email.id == email_id:
            return email
    return None


# ---------------------------------------------------------------------------
# In-memory calendar
# ---------------------------------------------------------------------------

_calendar: Dict[str, Event] = {}
_counter = 0


def _seed_existing() -> None:
    """One pre-existing commitment, so conflict detection has something to find.

    The PHYS 202 midterm below deliberately overlaps the exam email in the
    fixtures, which is what lets the agent report a real clash rather than an
    academic one.
    """
    if _calendar:
        return
    start = datetime(2026, 10, 15, 14, 0, tzinfo=_TZ)
    _calendar["gcal-demo-existing"] = Event(
        id="gcal:gcal-demo-existing",
        calendar_event_id="gcal-demo-existing",
        email_id="",
        title="PHYS 202 Midterm (already on calendar)",
        event_type="calendar",
        start_time=start,
        end_time=start + timedelta(hours=1, minutes=30),
        description="Pre-existing commitment used to demonstrate conflict detection.",
        location="Science Building, Room 301",
        all_day=False,
        status="auto_added",
        created_at=datetime.now(timezone.utc),
    )


def calendar_insert(event: Event) -> str:
    """Record an event and return a synthetic Google-style id."""
    global _counter
    _seed_existing()
    _counter += 1
    cal_id = f"gcal-demo-{_counter:03d}"
    stored = event.model_copy(update={"calendar_event_id": cal_id})
    _calendar[cal_id] = stored
    return cal_id


def calendar_find_duplicate(title: str, day: datetime) -> Optional[str]:
    _seed_existing()
    target = title.strip().casefold()
    day_local = _aware(day).date()
    for cal_id, event in _calendar.items():
        if (
            event.title.strip().casefold() == target
            and _aware(event.start_time).date() == day_local
        ):
            return cal_id
    return None


def calendar_list(days: int = 14) -> List[Event]:
    _seed_existing()
    now = datetime.now(_TZ)
    horizon = now + timedelta(days=days)
    events = [
        e
        for e in _calendar.values()
        if now - timedelta(days=1) <= _aware(e.start_time) <= horizon
    ]
    events.sort(key=lambda e: _aware(e.start_time))
    return events


def calendar_conflicts(start: datetime, end: datetime) -> List[Event]:
    _seed_existing()
    start_local, end_local = _aware(start), _aware(end)
    return [
        e
        for e in _calendar.values()
        if _aware(e.start_time) < end_local
        and _aware(e.end_time or e.start_time + timedelta(hours=1)) > start_local
    ]


def calendar_delete(calendar_event_id: str) -> bool:
    _calendar.pop(calendar_event_id, None)
    return True
