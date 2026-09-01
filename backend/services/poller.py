"""
Background email poller.

Changes from the previous version:

* Classification runs with bounded concurrency instead of strictly sequentially,
  so a first run over a full inbox does not take minutes.
* An email whose classification raises is counted and eventually dead-lettered.
  Previously it was never marked processed, so it was re-sent to the model every
  two minutes indefinitely — unbounded token spend on a permanently broken email.
* SSE events carry the agent's tool-call trace, which is what the UI activity
  panel renders.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Optional, Set

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from backend.config import (
    EMAIL_FETCH_LIMIT,
    MAX_CONCURRENT_CLASSIFICATIONS,
    POLL_INTERVAL_SECONDS,
)
from backend.agent.classifier import ClassificationError, classify
from backend.services import gmail_service
from backend.services.event_handler import handle_classification
from backend.storage import state_store

logger = logging.getLogger(__name__)

scheduler: Optional[AsyncIOScheduler] = None
sse_clients: Set[asyncio.Queue] = set()

_poll_lock = asyncio.Lock()
"""Prevents overlapping cycles when a run outlives the interval."""

_SSE_QUEUE_MAX = 100


# ---------------------------------------------------------------------------
# SSE
# ---------------------------------------------------------------------------


def add_sse_client(queue: asyncio.Queue) -> None:
    sse_clients.add(queue)
    logger.info("SSE client connected (%d total)", len(sse_clients))


def remove_sse_client(queue: asyncio.Queue) -> None:
    sse_clients.discard(queue)
    logger.info("SSE client disconnected (%d remaining)", len(sse_clients))


async def broadcast(event: dict[str, Any]) -> None:
    """Fan an event out to every connected client, dropping slow ones."""
    if not sse_clients:
        return
    stale = []
    for queue in list(sse_clients):
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            logger.warning("SSE queue full; dropping client")
            stale.append(queue)
        except Exception as exc:  # noqa: BLE001
            logger.error("SSE delivery failed: %s", exc)
            stale.append(queue)
    for queue in stale:
        sse_clients.discard(queue)


# ---------------------------------------------------------------------------
# Polling
# ---------------------------------------------------------------------------


async def process_email(email_id: str, subject: str = "") -> dict[str, Any]:
    """Classify and act on a single email. Never raises.

    Returns a summary describing what happened, suitable for SSE.
    """
    try:
        full = await asyncio.to_thread(gmail_service.get_email_by_id, email_id)
        if full is None:
            attempts = state_store.record_failure(email_id, "Could not fetch email body")
            return {"email_id": email_id, "status": "fetch_failed", "attempts": attempts}

        outcome = await classify(full)
        result = await handle_classification(
            email_id,
            outcome.classification,
            subject=full.subject,
            trace=outcome.trace,
            context="poller",
        )

        if not result.success:
            attempts = state_store.record_failure(email_id, result.error or result.action)
            return {
                "email_id": email_id,
                "status": result.action,
                "error": result.error,
                "attempts": attempts,
            }

        return {
            "email_id": email_id,
            "email_subject": full.subject,
            "status": result.action,
            "classification": outcome.classification.model_dump(mode="json"),
            "trace": outcome.trace,
            "refused": outcome.refused,
            "event": result.event.model_dump(mode="json") if result.event else None,
        }

    except ClassificationError as exc:
        attempts = state_store.record_failure(email_id, str(exc))
        logger.warning("Classification failed for %s (attempt %d): %s", email_id, attempts, exc)
        return {
            "email_id": email_id,
            "status": "classification_failed",
            "error": str(exc),
            "attempts": attempts,
        }
    except Exception as exc:  # noqa: BLE001
        attempts = state_store.record_failure(email_id, str(exc))
        logger.error("Unexpected error on %s: %s", email_id, exc, exc_info=True)
        return {
            "email_id": email_id,
            "status": "error",
            "error": str(exc),
            "attempts": attempts,
        }


async def poll_emails() -> dict[str, Any]:
    """Run one polling cycle. Never raises."""
    if _poll_lock.locked():
        logger.info("Poll already in progress; skipping this tick")
        return {"skipped": True}

    async with _poll_lock:
        await broadcast({"type": "poll_started", "at": _now()})

        result = await asyncio.to_thread(gmail_service.fetch_emails, EMAIL_FETCH_LIMIT)

        if not result.ok:
            logger.warning("Gmail fetch failed: %s", result.status.value)
            await broadcast(
                {
                    "type": "poll_error",
                    "reason": result.message(),
                    "detail": result.error,
                    "at": _now(),
                }
            )
            return {"error": result.message(), "detail": result.error}

        pending = [
            e
            for e in result.emails
            if not state_store.is_processed(e.id) and not state_store.is_dead_lettered(e.id)
        ]

        if not pending:
            await broadcast(
                {"type": "poll_complete", "processed": 0, "total": len(result.emails), "at": _now()}
            )
            return {"processed": 0, "total": len(result.emails)}

        logger.info("Processing %d new email(s)", len(pending))

        semaphore = asyncio.Semaphore(MAX_CONCURRENT_CLASSIFICATIONS)

        async def _guarded(email) -> dict[str, Any]:
            async with semaphore:
                summary = await process_email(email.id, email.subject)
                await broadcast({"type": "classification", "at": _now(), **summary})
                return summary

        summaries = await asyncio.gather(
            *(_guarded(e) for e in pending), return_exceptions=True
        )

        succeeded = sum(
            1
            for s in summaries
            if isinstance(s, dict)
            and s.get("status") in ("auto_added", "suggested", "ignored", "already_present")
        )

        await broadcast(
            {
                "type": "poll_complete",
                "processed": succeeded,
                "attempted": len(pending),
                "total": len(result.emails),
                "at": _now(),
            }
        )
        logger.info("Cycle complete: %d/%d succeeded", succeeded, len(pending))
        return {"processed": succeeded, "attempted": len(pending), "total": len(result.emails)}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Scheduler control
# ---------------------------------------------------------------------------


def start_polling() -> None:
    """Start the background poller. APScheduler cannot restart after shutdown,
    so a fresh scheduler is created each time."""
    global scheduler
    if is_running():
        logger.warning("Poller already running")
        return
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        poll_emails,
        "interval",
        seconds=POLL_INTERVAL_SECONDS,
        id="email_poller",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    logger.info("Poller started (every %ds)", POLL_INTERVAL_SECONDS)


def stop_polling() -> None:
    global scheduler
    if not is_running():
        return
    assert scheduler is not None
    scheduler.shutdown(wait=False)
    scheduler = None
    logger.info("Poller stopped")


def is_running() -> bool:
    return scheduler is not None and scheduler.running
