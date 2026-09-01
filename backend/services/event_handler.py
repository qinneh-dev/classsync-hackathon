"""
Acts on a classification. Single place that decides what happens to an email.

The bug this module used to contain: when a classification arrived with
``category=academic_deadline`` but no ``event_details``, it logged a warning,
marked the email processed, and returned ``success: True``. The deadline was
silently dropped and never retried. That path no longer exists — the classifier
rejects that combination outright, and everything here reports honestly.

It also adds a confidence gate. Writing to someone's calendar without asking is
the most intrusive thing ClassSync does, so a low-confidence deadline is
downgraded to a suggestion rather than acted on.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

from backend.config import CONFIDENCE_AUTO_ADD_THRESHOLD
from backend.models.schemas import (
    CalendarWriteStatus,
    CategoryEnum,
    Classification,
    Event,
    EventDetails,
    StatusEnum,
)
from backend.services import calendar_service
from backend.storage import state_store

logger = logging.getLogger(__name__)


@dataclass
class HandleResult:
    """What actually happened to an email."""

    success: bool
    action: str
    event: Optional[Event] = None
    error: Optional[str] = None
    downgraded: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "action": self.action,
            "event": self.event.model_dump(mode="json") if self.event else None,
            "error": self.error,
            "downgraded": self.downgraded,
        }


def build_event(
    details: EventDetails,
    email_id: str,
    status: StatusEnum,
    confidence: float = 1.0,
    reasoning: str = "",
) -> Event:
    """Turn extracted details into a storable event."""
    end_time = None
    if not details.all_day:
        end_time = details.due_date + timedelta(hours=1)

    return Event(
        id=str(uuid4()),
        calendar_event_id=None,
        email_id=email_id,
        title=details.title,
        event_type=details.event_type,
        start_time=details.due_date,
        end_time=end_time,
        description=details.description,
        location=details.location,
        all_day=details.all_day,
        status=status,
        confidence=confidence,
        reasoning=reasoning,
        created_at=datetime.now(timezone.utc),
    )


async def handle_classification(
    email_id: str,
    classification: Classification,
    subject: str = "",
    trace: Optional[List[dict]] = None,
    context: str = "unknown",
) -> HandleResult:
    """Execute the action implied by a classification.

    Contract: the email is marked processed only when a terminal decision was
    reached. A calendar write that failed is *not* terminal, so the email stays
    eligible for retry.
    """
    state_store.add_classification_history(email_id, classification, subject, trace)

    category = classification.category

    if category is CategoryEnum.irrelevant:
        state_store.add_processed_email(email_id)
        logger.info("[%s] %s irrelevant: %s", context, email_id, classification.reasoning[:120])
        return HandleResult(success=True, action="ignored")

    details = classification.event_details
    if details is None:
        # The classifier guarantees this cannot happen. Treat it as a bug, loudly,
        # rather than swallowing it as the previous implementation did.
        msg = (
            f"{category.value} for {email_id} carried no event_details; "
            "refusing to mark it processed."
        )
        logger.error("[%s] %s", context, msg)
        return HandleResult(success=False, action="invalid_classification", error=msg)

    # Confidence gate: an uncertain deadline becomes a suggestion.
    downgraded = False
    if (
        category is CategoryEnum.academic_deadline
        and classification.confidence < CONFIDENCE_AUTO_ADD_THRESHOLD
    ):
        downgraded = True
        logger.info(
            "[%s] %s confidence %.2f below %.2f, suggesting instead of auto-adding",
            context,
            email_id,
            classification.confidence,
            CONFIDENCE_AUTO_ADD_THRESHOLD,
        )

    if category is CategoryEnum.academic_deadline and not downgraded:
        return _auto_add(email_id, classification, details, context)

    return _suggest(email_id, classification, details, context, downgraded)


def _auto_add(
    email_id: str,
    classification: Classification,
    details: EventDetails,
    context: str,
) -> HandleResult:
    """Write a confident academic deadline straight to the calendar."""
    event = build_event(
        details,
        email_id,
        StatusEnum.auto_added,
        classification.confidence,
        classification.reasoning,
    )

    result = calendar_service.create_event(event)

    if result.status is CalendarWriteStatus.unauthenticated:
        # Not a failure of classification. Keep it retryable so the deadline is
        # not lost just because Google was disconnected at that moment.
        logger.warning("[%s] %s not written: Google not connected", context, email_id)
        return HandleResult(
            success=False,
            action="deferred_unauthenticated",
            event=event,
            error=result.error,
        )

    if result.status is CalendarWriteStatus.failed:
        logger.error("[%s] calendar write failed for %s: %s", context, email_id, result.error)
        return HandleResult(
            success=False, action="calendar_write_failed", event=event, error=result.error
        )

    event.calendar_event_id = result.calendar_event_id
    event.status = StatusEnum.auto_added
    state_store.add_auto_event(event)
    state_store.add_processed_email(email_id)

    action = "auto_added" if result.status is CalendarWriteStatus.created else "already_present"
    logger.info("[%s] %s -> %s '%s'", context, email_id, action, event.title)
    return HandleResult(success=True, action=action, event=event)


def _suggest(
    email_id: str,
    classification: Classification,
    details: EventDetails,
    context: str,
    downgraded: bool,
) -> HandleResult:
    """Queue an event for the student to approve."""
    event = build_event(
        details,
        email_id,
        StatusEnum.suggested,
        classification.confidence,
        classification.reasoning,
    )
    state_store.add_suggested_event(event)
    state_store.add_processed_email(email_id)
    logger.info("[%s] %s suggested '%s'", context, email_id, event.title)
    return HandleResult(
        success=True, action="suggested", event=event, downgraded=downgraded
    )


async def approve_suggested_event(event_id: str) -> HandleResult:
    """Approve a suggestion and write it to the calendar."""
    event = state_store.get_suggested_event(event_id)
    if event is None:
        return HandleResult(
            success=False, action="not_found", error=f"No suggested event {event_id}"
        )

    result = calendar_service.create_event(event)
    if not result.ok:
        return HandleResult(
            success=False,
            action="calendar_write_failed",
            event=event,
            error=result.error or result.status.value,
        )

    event.calendar_event_id = result.calendar_event_id
    event.status = StatusEnum.auto_added
    state_store.add_auto_event(event)
    state_store.remove_suggested_event(event_id)
    state_store.record_approval(event)
    logger.info("Approved '%s' -> %s", event.title, event.calendar_event_id)
    return HandleResult(success=True, action="approved", event=event)


async def reject_suggested_event(event_id: str) -> HandleResult:
    """Dismiss a suggestion and remember the preference.

    The rejection is recorded so ``recall_user_preferences`` can teach the agent
    to stop proposing this kind of event.
    """
    event = state_store.remove_suggested_event(event_id)
    if event is None:
        return HandleResult(
            success=False, action="not_found", error=f"No suggested event {event_id}"
        )
    state_store.record_rejection(event)
    logger.info("Rejected '%s' (type=%s)", event.title, event.event_type)
    return HandleResult(success=True, action="rejected", event=event)
