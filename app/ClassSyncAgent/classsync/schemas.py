"""
The classification contract.

This package is the single source of truth for how ClassSync describes a
decision about an email. It deliberately lives inside the agent directory
because AgentCore CodeZip only packages ``codeLocation``, so anything the
deployed agent needs must be here. The local backend imports these same
definitions, which keeps one contract rather than two that drift.

Every field carries a description because the model reads them: this schema is
passed to Strands as ``structured_output_model``, so the descriptions are part of
the prompt, not just documentation.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class CategoryEnum(str, Enum):
    """What kind of email this is, and therefore what ClassSync does with it."""

    academic_deadline = "academic_deadline"
    """Graded coursework with a real deadline. Written to the calendar."""

    optional_event = "optional_event"
    """A dated event that is not graded. Suggested, never written unasked."""

    irrelevant = "irrelevant"
    """Nothing to schedule."""


class EventDetails(BaseModel):
    """Event information extracted from an email."""

    title: str = Field(
        description=(
            "Short and recognisable at a glance. Include the course code when "
            "present, e.g. 'CS 101 - Homework 5'. Max 100 characters."
        )
    )
    event_type: str = Field(
        description=(
            "For academic_deadline: assignment, exam, project, quiz, paper, lab. "
            "For optional_event: meeting, talk, fair, workshop, social."
        )
    )
    due_date: datetime = Field(
        description=(
            "The deadline or event start, ISO 8601, in the student's LOCAL "
            "timezone as reported by get_current_datetime. Do not convert to UTC. "
            "'Due midnight' means 23:59 on that date. A date range uses the start."
        )
    )
    description: Optional[str] = Field(
        default=None, description="One or two lines of useful specifics. Max 200 chars."
    )
    location: Optional[str] = Field(
        default=None, description="Building and room, or a URL. Null if not stated."
    )
    all_day: bool = Field(
        default=False,
        description="True only when no time of day appears anywhere in the email.",
    )

    model_config = ConfigDict(from_attributes=True)


class Classification(BaseModel):
    """The agent's decision about one email."""

    category: CategoryEnum = Field(description="Exactly one of the three categories.")
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description=(
            "Honest confidence. Below 0.75 an academic deadline is downgraded to a "
            "suggestion instead of being written to the calendar, so a low score is "
            "a useful signal rather than a failure. Reserve above 0.9 for emails "
            "where both the category and the date are unambiguous."
        ),
    )
    reasoning: str = Field(
        default="",
        description=(
            "One sentence in the email's own language, explaining the decision in "
            "terms the student would find useful. Mention how a relative date was "
            "resolved and any calendar conflict found."
        ),
    )
    event_details: Optional[EventDetails] = Field(
        default=None,
        description=(
            "Required for academic_deadline and optional_event. Must be null for "
            "irrelevant."
        ),
    )

    model_config = ConfigDict(from_attributes=True)


SCHEDULABLE = (CategoryEnum.academic_deadline, CategoryEnum.optional_event)
"""Categories that place something on a calendar and therefore require details."""


class ContractViolation(ValueError):
    """A classification that cannot be acted on.

    The original system could return ``academic_deadline`` with no event details.
    Downstream code logged a warning, marked the email processed, and reported
    success, so the deadline was silently discarded and never retried. Raising
    here makes that state unrepresentable rather than merely discouraged.
    """


def validate(classification: Classification, email_id: str = "?") -> Classification:
    """Enforce the invariants the rest of the system relies on.

    Raises:
        ContractViolation: a schedulable category arrived without event details.
    """
    if classification.category in SCHEDULABLE and classification.event_details is None:
        raise ContractViolation(
            f"Email {email_id} was classified as {classification.category.value} but "
            "carried no event_details, so there is nothing to schedule."
        )

    if classification.category is CategoryEnum.irrelevant and classification.event_details:
        # Harmless model inconsistency: normalise instead of failing.
        classification = classification.model_copy(update={"event_details": None})

    details = classification.event_details
    if details is not None:
        classification = classification.model_copy(
            update={
                "event_details": details.model_copy(
                    update={
                        "title": details.title.strip()[:100],
                        "event_type": (details.event_type or "event").strip()[:50] or "event",
                        "description": (
                            details.description.strip()[:200]
                            if details.description
                            else None
                        ),
                        "location": (
                            details.location.strip()[:200] if details.location else None
                        ),
                    }
                )
            }
        )

    return classification
