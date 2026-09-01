"""
Tests for the action layer.

Two behaviours matter most:

* A failed calendar write must NOT mark the email processed. The old code marked
  it regardless, so a deadline lost to a transient Google error was gone forever.
* A low-confidence deadline is downgraded to a suggestion instead of being
  written to the calendar unasked.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.models.schemas import (
    CalendarWriteStatus,
    CategoryEnum,
    Classification,
    EventDetails,
    StatusEnum,
)
from backend.services import calendar_service, event_handler
from backend.services.calendar_service import CalendarWriteResult
from backend.storage import state_store


def _classification(category, confidence, details=None) -> Classification:
    return Classification(
        category=category,
        confidence=confidence,
        reasoning="test",
        event_details=details,
    )


def _details() -> EventDetails:
    return EventDetails(
        title="CS 101 - Homework 5",
        event_type="homework",
        due_date=datetime(2026, 9, 4, 23, 59, tzinfo=timezone.utc),
        description=None,
        location=None,
        all_day=False,
    )


@pytest.fixture
def calendar_succeeds(monkeypatch):
    calls = []

    def _create(event):
        calls.append(event)
        return CalendarWriteResult(
            status=CalendarWriteStatus.created, calendar_event_id="gcal-abc-123"
        )

    monkeypatch.setattr(calendar_service, "create_event", _create)
    return calls


@pytest.fixture
def calendar_fails(monkeypatch):
    monkeypatch.setattr(
        calendar_service,
        "create_event",
        lambda event: CalendarWriteResult(
            status=CalendarWriteStatus.failed, error="Google 500"
        ),
    )


@pytest.fixture
def calendar_unauthenticated(monkeypatch):
    monkeypatch.setattr(
        calendar_service,
        "create_event",
        lambda event: CalendarWriteResult(
            status=CalendarWriteStatus.unauthenticated, error="not connected"
        ),
    )


class TestIrrelevant:
    @pytest.mark.asyncio
    async def test_irrelevant_is_marked_processed_and_creates_nothing(self):
        result = await event_handler.handle_classification(
            "email-1", _classification(CategoryEnum.irrelevant, 0.99)
        )
        assert result.success
        assert result.action == "ignored"
        assert result.event is None
        assert state_store.is_processed("email-1")
        assert state_store.get_auto_events() == []


class TestConfidentDeadline:
    @pytest.mark.asyncio
    async def test_high_confidence_deadline_is_auto_added(self, calendar_succeeds):
        result = await event_handler.handle_classification(
            "email-2",
            _classification(CategoryEnum.academic_deadline, 0.95, _details()),
        )
        assert result.success
        assert result.action == "auto_added"
        assert len(calendar_succeeds) == 1
        assert state_store.is_processed("email-2")

    @pytest.mark.asyncio
    async def test_google_event_id_is_persisted(self, calendar_succeeds):
        """Without this the event cannot later be found or deleted."""
        result = await event_handler.handle_classification(
            "email-3",
            _classification(CategoryEnum.academic_deadline, 0.95, _details()),
        )
        assert result.event.calendar_event_id == "gcal-abc-123"
        assert state_store.get_auto_events()[0].calendar_event_id == "gcal-abc-123"

    @pytest.mark.asyncio
    async def test_internal_id_is_distinct_from_google_id(self, calendar_succeeds):
        result = await event_handler.handle_classification(
            "email-4",
            _classification(CategoryEnum.academic_deadline, 0.95, _details()),
        )
        assert result.event.id != result.event.calendar_event_id


class TestConfidenceGate:
    @pytest.mark.asyncio
    async def test_low_confidence_deadline_is_suggested_not_written(
        self, calendar_succeeds
    ):
        """Writing to a calendar unasked is the most intrusive action available,
        so uncertainty must cost the automation, not the student."""
        result = await event_handler.handle_classification(
            "email-5",
            _classification(CategoryEnum.academic_deadline, 0.40, _details()),
        )
        assert result.success
        assert result.action == "suggested"
        assert result.downgraded is True
        assert calendar_succeeds == [], "nothing should have been written"
        assert len(state_store.get_suggested_events()) == 1


class TestFailureIsNotSuccess:
    @pytest.mark.asyncio
    async def test_calendar_failure_leaves_email_unprocessed(self, calendar_fails):
        """The central regression: a failed write must stay retryable."""
        result = await event_handler.handle_classification(
            "email-6",
            _classification(CategoryEnum.academic_deadline, 0.95, _details()),
        )
        assert result.success is False
        assert result.action == "calendar_write_failed"
        assert not state_store.is_processed("email-6")

    @pytest.mark.asyncio
    async def test_unauthenticated_defers_rather_than_dropping(
        self, calendar_unauthenticated
    ):
        result = await event_handler.handle_classification(
            "email-7",
            _classification(CategoryEnum.academic_deadline, 0.95, _details()),
        )
        assert result.success is False
        assert result.action == "deferred_unauthenticated"
        assert not state_store.is_processed("email-7")

    @pytest.mark.asyncio
    async def test_schedulable_without_details_is_refused(self):
        """Defence in depth: the classifier blocks this, and so does this layer."""
        result = await event_handler.handle_classification(
            "email-8",
            _classification(CategoryEnum.academic_deadline, 0.95, None),
        )
        assert result.success is False
        assert result.action == "invalid_classification"
        assert not state_store.is_processed("email-8")


class TestApproveAndReject:
    @pytest.mark.asyncio
    async def test_approval_writes_to_calendar_and_records_preference(
        self, calendar_succeeds, suggested_event
    ):
        state_store.add_suggested_event(suggested_event)
        result = await event_handler.approve_suggested_event(suggested_event.id)

        assert result.success
        assert result.event.calendar_event_id == "gcal-abc-123"
        assert result.event.status is StatusEnum.auto_added
        assert state_store.get_suggested_events() == []
        assert state_store.get_preferences()["approved_types"][
            suggested_event.event_type
        ] == 1

    @pytest.mark.asyncio
    async def test_rejection_removes_and_teaches(self, suggested_event):
        state_store.add_suggested_event(suggested_event)
        result = await event_handler.reject_suggested_event(suggested_event.id)

        assert result.success
        assert state_store.get_suggested_events() == []
        assert state_store.get_preferences()["rejection_counts"][
            suggested_event.event_type
        ] == 1

    @pytest.mark.asyncio
    async def test_approving_unknown_event_is_not_found(self):
        result = await event_handler.approve_suggested_event("no-such-id")
        assert result.success is False
        assert result.action == "not_found"

    @pytest.mark.asyncio
    async def test_failed_approval_keeps_the_suggestion(
        self, calendar_fails, suggested_event
    ):
        """A student should not lose the suggestion because Google hiccupped."""
        state_store.add_suggested_event(suggested_event)
        result = await event_handler.approve_suggested_event(suggested_event.id)

        assert result.success is False
        assert len(state_store.get_suggested_events()) == 1


class TestDuplicateHandling:
    @pytest.mark.asyncio
    async def test_duplicate_counts_as_present_not_failed(self, monkeypatch):
        """The old code returned the truthy string "DUPLICATE" and stored it as a
        Google event id."""
        monkeypatch.setattr(
            calendar_service,
            "create_event",
            lambda event: CalendarWriteResult(
                status=CalendarWriteStatus.duplicate, calendar_event_id="gcal-existing"
            ),
        )
        result = await event_handler.handle_classification(
            "email-9",
            _classification(CategoryEnum.academic_deadline, 0.95, _details()),
        )
        assert result.success
        assert result.action == "already_present"
        assert result.event.calendar_event_id == "gcal-existing"
        assert state_store.is_processed("email-9")
