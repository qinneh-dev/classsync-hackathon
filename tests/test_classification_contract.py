"""
Regression guards for the defect that made ClassSync produce no calendar events.

The original pipeline could return ``category=academic_deadline`` with
``event_details=None``. Downstream code logged a warning, marked the email
processed, and reported success, so the deadline was silently discarded and
never retried. These tests make that state unrepresentable.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.agent.classifier import ClassificationError, _validate
from backend.models.schemas import CategoryEnum, Classification, EventDetails


def _details(**overrides) -> EventDetails:
    base = dict(
        title="CS 101 - Homework 5",
        event_type="homework",
        due_date=datetime(2026, 9, 4, 23, 59, tzinfo=timezone.utc),
        description="Submit via Canvas",
        location="Online",
        all_day=False,
    )
    base.update(overrides)
    return EventDetails(**base)


class TestSchedulableCategoriesRequireDetails:
    """The core invariant: if it goes on a calendar, it must have a date."""

    @pytest.mark.parametrize(
        "category",
        [CategoryEnum.academic_deadline, CategoryEnum.optional_event],
    )
    def test_missing_event_details_is_rejected(self, category):
        broken = Classification(
            category=category, confidence=0.95, reasoning="", event_details=None
        )
        with pytest.raises(ClassificationError) as excinfo:
            _validate(broken, "email-1")
        assert "event_details" in str(excinfo.value)

    @pytest.mark.parametrize(
        "category",
        [CategoryEnum.academic_deadline, CategoryEnum.optional_event],
    )
    def test_present_event_details_pass(self, category):
        good = Classification(
            category=category, confidence=0.9, reasoning="ok", event_details=_details()
        )
        validated = _validate(good, "email-1")
        assert validated.event_details is not None
        assert validated.category is category


class TestIrrelevantNormalisation:
    def test_irrelevant_may_omit_details(self):
        classification = Classification(
            category=CategoryEnum.irrelevant,
            confidence=0.99,
            reasoning="Newsletter",
            event_details=None,
        )
        assert _validate(classification, "email-2").event_details is None

    def test_stray_details_on_irrelevant_are_dropped(self):
        """Normalised rather than rejected: harmless model inconsistency."""
        classification = Classification(
            category=CategoryEnum.irrelevant,
            confidence=0.8,
            reasoning="Newsletter that mentioned a date",
            event_details=_details(),
        )
        assert _validate(classification, "email-3").event_details is None


class TestFieldNormalisation:
    def test_overlong_fields_are_trimmed_to_schema_limits(self):
        classification = Classification(
            category=CategoryEnum.academic_deadline,
            confidence=0.9,
            reasoning="",
            event_details=_details(
                title="T" * 250, description="D" * 500, location="L" * 400
            ),
        )
        details = _validate(classification, "email-4").event_details
        assert len(details.title) == 100
        assert len(details.description) == 200
        assert len(details.location) == 200

    def test_whitespace_is_stripped(self):
        classification = Classification(
            category=CategoryEnum.optional_event,
            confidence=0.7,
            reasoning="",
            event_details=_details(title="  Career Fair  "),
        )
        assert _validate(classification, "email-5").event_details.title == "Career Fair"

    def test_blank_event_type_defaults_rather_than_failing(self):
        classification = Classification(
            category=CategoryEnum.optional_event,
            confidence=0.7,
            reasoning="",
            event_details=_details(event_type=""),
        )
        assert _validate(classification, "email-6").event_details.event_type == "event"


class TestConfidenceBounds:
    """Pydantic enforces the range, so an out-of-band score cannot reach the
    action layer and skew the auto-add decision."""

    @pytest.mark.parametrize("bad", [-0.1, 1.5, 42.0])
    def test_out_of_range_confidence_is_rejected(self, bad):
        with pytest.raises(Exception):
            Classification(
                category=CategoryEnum.irrelevant, confidence=bad, event_details=None
            )

    @pytest.mark.parametrize("ok", [0.0, 0.5, 1.0])
    def test_in_range_confidence_is_accepted(self, ok):
        assert (
            Classification(
                category=CategoryEnum.irrelevant, confidence=ok, event_details=None
            ).confidence
            == ok
        )
