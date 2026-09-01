"""
Tests for the agent's tools.

The important one here is timezone consistency. ``get_current_date`` used to
return a UTC timestamp while labelling it ``Asia/Amman``. The agent therefore
resolved "next Thursday" against the wrong clock, and near midnight local time it
landed a full day off. The previous test suite asserted the UTC value, which
locked the bug in place.
"""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from backend.agent.tools import (
    get_current_datetime,
    get_trace,
    lookup_academic_calendar,
    recall_user_preferences,
    reset_trace,
)
from backend.config import PROJECT_ROOT, USER_TIMEZONE


@pytest.fixture(autouse=True)
def _clear_trace():
    reset_trace()
    yield
    reset_trace()


class TestGetCurrentDatetime:
    def test_reported_timezone_matches_reported_time(self):
        """The regression test. The offset in the timestamp must agree with the
        named timezone, not silently be UTC."""
        result = get_current_datetime()

        assert result["timezone"] == USER_TIMEZONE

        parsed = datetime.fromisoformat(result["local_datetime"])
        assert parsed.tzinfo is not None, "timestamp must be timezone-aware"

        expected_offset = datetime.now(ZoneInfo(USER_TIMEZONE)).utcoffset()
        assert parsed.utcoffset() == expected_offset

    def test_default_timezone_is_riyadh(self):
        """Built for Saudi universities, so the default must be Riyadh."""
        assert USER_TIMEZONE == "Asia/Riyadh"

    def test_local_date_and_weekday_agree(self):
        result = get_current_datetime()
        parsed = datetime.fromisoformat(result["local_datetime"])
        assert result["local_date"] == parsed.strftime("%Y-%m-%d")
        assert result["weekday"] == parsed.strftime("%A")

    def test_upcoming_weekdays_resolve_forward_only(self):
        """"Next Thursday" must be in the future, which is the whole point."""
        result = get_current_datetime()
        today = datetime.fromisoformat(result["local_datetime"]).date()
        for name, iso in result["upcoming_weekdays"].items():
            resolved = datetime.strptime(iso, "%Y-%m-%d").date()
            assert resolved > today, f"{name} resolved to {resolved}, not in the future"
            assert resolved.strftime("%A").lower() == name

    def test_upcoming_weekdays_covers_every_day(self):
        assert len(get_current_datetime()["upcoming_weekdays"]) == 7

    def test_call_is_recorded_in_trace(self):
        """The UI activity panel renders this trace, so it must be populated."""
        get_current_datetime()
        trace = get_trace()
        assert len(trace) == 1
        assert trace[0]["tool"] == "get_current_datetime"


class TestLookupAcademicCalendar:
    def test_seed_data_exists_and_is_valid_json(self):
        seed = PROJECT_ROOT / "infra" / "seed" / "academic_calendar.json"
        assert seed.exists(), "the tool degrades to an error without this file"
        data = json.loads(seed.read_text(encoding="utf-8"))
        assert data["key_dates"], "seed must contain key dates"

    def test_unfiltered_lookup_returns_all_dates(self):
        result = lookup_academic_calendar()
        assert result["term"]
        assert len(result["key_dates"]) >= 5

    def test_filter_narrows_results(self):
        finals = lookup_academic_calendar("finals")
        assert finals["key_dates"]
        assert all("final" in d["name"].lower() for d in finals["key_dates"])

    def test_filter_matches_category_as_well_as_name(self):
        result = lookup_academic_calendar("registration")
        assert result["key_dates"]

    def test_arabic_query_matches_arabic_names(self):
        """Arabic emails will produce Arabic queries; both must work."""
        result = lookup_academic_calendar("الاختبارات")
        assert result["key_dates"], "Arabic filter returned nothing"

    def test_unmatched_filter_returns_empty_not_error(self):
        result = lookup_academic_calendar("zzz-nonexistent")
        assert result["key_dates"] == []
        assert "error" not in result

    def test_every_date_is_parseable(self):
        for entry in lookup_academic_calendar()["key_dates"]:
            datetime.strptime(entry["date"], "%Y-%m-%d")


class TestRecallUserPreferences:
    def test_empty_store_reports_no_preferences(self):
        result = recall_user_preferences()
        assert result["rejected_types"] == []
        assert "No strong preferences" in result["guidance"]

    def test_two_rejections_of_a_type_become_guidance(self, suggested_event):
        """One rejection is noise; a repeated one is a signal worth acting on."""
        from backend.storage import state_store

        state_store.record_rejection(suggested_event)
        assert recall_user_preferences()["rejected_types"] == []

        state_store.record_rejection(suggested_event)
        result = recall_user_preferences()
        assert suggested_event.event_type in result["rejected_types"]
        assert suggested_event.event_type in result["guidance"]
