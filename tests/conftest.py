"""Shared pytest fixtures.

Every test runs against a throwaway data directory so no test can read or
clobber the developer's real tokens and state.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

# Must be set before backend.config is first imported.
_TMP = Path(tempfile.mkdtemp(prefix="classsync-test-"))
os.environ["CLASSSYNC_DATA_DIR"] = str(_TMP)
os.environ.setdefault("CLASSSYNC_TIMEZONE", "Asia/Riyadh")
os.environ.setdefault("AWS_REGION", "us-west-2")

from backend.models.schemas import (  # noqa: E402
    CategoryEnum,
    Classification,
    Email,
    Event,
    EventDetails,
    StatusEnum,
)
from backend.storage.state_store import StateStore  # noqa: E402

RIYADH = ZoneInfo("Asia/Riyadh")


@pytest.fixture(autouse=True)
def clean_state(tmp_path, monkeypatch):
    """Give each test an isolated, empty state store."""
    from backend import config

    monkeypatch.setattr(config, "STATE_FILE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(config, "TOKEN_FILE_PATH", tmp_path / "tokens.json")
    StateStore._drop_instance()
    yield
    StateStore._drop_instance()


@pytest.fixture
def deadline_email() -> Email:
    return Email(
        id="email-deadline-1",
        subject="CS 101: Homework 5 due this Friday",
        sender="prof.smith@university.edu",
        body="Homework 5 is due this Friday at 11:59 PM. Submit via Canvas.",
        received_date=datetime.now(timezone.utc),
        is_read=False,
        labels=["INBOX", "UNREAD"],
    )


@pytest.fixture
def event_details() -> EventDetails:
    return EventDetails(
        title="CS 101 - Homework 5",
        event_type="homework",
        due_date=datetime(2026, 9, 4, 23, 59, tzinfo=RIYADH),
        description="Submit via Canvas",
        location=None,
        all_day=False,
    )


@pytest.fixture
def confident_deadline(event_details) -> Classification:
    return Classification(
        category=CategoryEnum.academic_deadline,
        confidence=0.95,
        reasoning="Graded homework with an explicit Friday deadline.",
        event_details=event_details,
    )


@pytest.fixture
def suggested_event(event_details) -> Event:
    return Event(
        id="internal-uuid-1",
        calendar_event_id=None,
        email_id="email-1",
        title="Career Fair",
        event_type="fair",
        start_time=datetime.now(RIYADH) + timedelta(days=5),
        end_time=None,
        description=None,
        location="Student Center",
        all_day=False,
        status=StatusEnum.suggested,
        confidence=0.8,
        reasoning="Optional campus event.",
        created_at=datetime.now(timezone.utc),
    )
