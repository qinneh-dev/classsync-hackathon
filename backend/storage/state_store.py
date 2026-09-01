"""
Persistent state for ClassSync.

Adds three things the previous version lacked:

* A public ``reset()``. Route handlers were reaching into ``_processed_emails``
  and friends directly, and cleared different subsets in different places.
* Attempt counting, so an email that cannot be classified is retried a bounded
  number of times and then dead-lettered instead of being re-sent to the model
  every two minutes forever.
* Preference tracking, which is what the agent's ``recall_user_preferences``
  tool reads. Rejecting the same kind of suggestion twice teaches it to stop.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

from backend import config
from backend.models.schemas import Classification, Event, StatusEnum

logger = logging.getLogger(__name__)

_HISTORY_CAP = 500
"""Bound on classification history so the state file cannot grow without limit."""


class StateStore:
    """Process-wide state, persisted to a JSON file after each mutation."""

    _instance: Optional["StateStore"] = None
    _lock = threading.RLock()

    def __init__(self) -> None:
        self._processed: Set[str] = set()
        self._failed: Dict[str, int] = {}
        self._dead_lettered: Dict[str, str] = {}
        self._history: List[dict] = []
        self._suggested: Dict[str, Event] = {}
        self._auto: List[Event] = []
        self._approvals: Counter = Counter()
        self._rejections: Counter = Counter()
        self._loaded = False

    # -- singleton ---------------------------------------------------------

    @classmethod
    def get_instance(cls) -> "StateStore":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
                cls._instance.load()
            return cls._instance

    @classmethod
    def _drop_instance(cls) -> None:
        """Test hook."""
        with cls._lock:
            cls._instance = None

    # -- processed / failure tracking --------------------------------------

    def add_processed_email(self, email_id: str) -> None:
        with self._lock:
            self._processed.add(email_id)
            self._failed.pop(email_id, None)
            self.save()

    def is_processed(self, email_id: str) -> bool:
        return email_id in self._processed

    def get_processed_emails(self) -> Set[str]:
        return set(self._processed)

    def record_failure(self, email_id: str, error: str) -> int:
        """Count a failed attempt. Returns the new attempt total.

        Once the cap is reached the email is dead-lettered: never retried, but
        kept visible so the failure is auditable rather than invisible.
        """
        with self._lock:
            attempts = self._failed.get(email_id, 0) + 1
            self._failed[email_id] = attempts
            if attempts >= config.MAX_CLASSIFY_ATTEMPTS:
                self._dead_lettered[email_id] = error[:500]
                self._processed.add(email_id)
                logger.error(
                    "Email %s dead-lettered after %d attempts: %s",
                    email_id,
                    attempts,
                    error[:200],
                )
            self.save()
            return attempts

    def is_dead_lettered(self, email_id: str) -> bool:
        return email_id in self._dead_lettered

    def get_dead_letters(self) -> Dict[str, str]:
        return dict(self._dead_lettered)

    # -- history -----------------------------------------------------------

    def add_classification_history(
        self,
        email_id: str,
        classification: Classification,
        subject: str = "",
        trace: Optional[List[dict]] = None,
    ) -> None:
        with self._lock:
            self._history.append(
                {
                    "email_id": email_id,
                    "subject": subject,
                    "classification": classification.model_dump(mode="json"),
                    "trace": trace or [],
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )
            if len(self._history) > _HISTORY_CAP:
                self._history = self._history[-_HISTORY_CAP:]
            self.save()

    def get_classification_history(self, limit: int = 100) -> List[dict]:
        return self._history[-limit:][::-1]

    # -- events ------------------------------------------------------------

    def add_suggested_event(self, event: Event) -> str:
        """Store an event awaiting approval, deduplicated by source email."""
        with self._lock:
            for existing in self._suggested.values():
                if existing.email_id == event.email_id:
                    return existing.id
            self._suggested[event.id] = event
            self.save()
            return event.id

    def get_suggested_events(self) -> List[Event]:
        return list(self._suggested.values())

    def get_suggested_event(self, event_id: str) -> Optional[Event]:
        return self._suggested.get(event_id)

    def remove_suggested_event(self, event_id: str) -> Optional[Event]:
        with self._lock:
            event = self._suggested.pop(event_id, None)
            if event:
                self.save()
            return event

    def add_auto_event(self, event: Event) -> None:
        with self._lock:
            if any(e.email_id == event.email_id for e in self._auto):
                return
            self._auto.append(event)
            self.save()

    def get_auto_events(self, limit: int = 50) -> List[Event]:
        return self._auto[-limit:][::-1]

    # -- preferences -------------------------------------------------------

    def record_approval(self, event: Event) -> None:
        with self._lock:
            self._approvals[event.event_type] += 1
            self.save()

    def record_rejection(self, event: Event) -> None:
        with self._lock:
            self._rejections[event.event_type] += 1
            self.save()

    def get_preferences(self) -> Dict[str, Any]:
        """Shape consumed by the agent's ``recall_user_preferences`` tool."""
        rejected = [t for t, n in self._rejections.items() if n >= 2]
        return {
            "approved_types": dict(self._approvals),
            "rejected_types": rejected,
            "rejection_counts": dict(self._rejections),
            "guidance": (
                "The student has repeatedly rejected these event types: "
                f"{', '.join(rejected)}. Classify similar emails as irrelevant "
                "and say that this is why."
            )
            if rejected
            else "No strong preferences recorded yet.",
        }

    # -- lifecycle ---------------------------------------------------------

    def reset(self, keep_preferences: bool = True) -> None:
        """Clear per-account state. Preferences survive by default, because they
        are what the agent has learned about the student and are expensive to
        rebuild."""
        with self._lock:
            self._processed.clear()
            self._failed.clear()
            self._dead_lettered.clear()
            self._history.clear()
            self._suggested.clear()
            self._auto.clear()
            if not keep_preferences:
                self._approvals.clear()
                self._rejections.clear()
            self.save()
            logger.info("State reset (preferences kept=%s)", keep_preferences)

    def save(self) -> None:
        """Atomically persist state: write a temp file, then rename over the target."""
        try:
            config.STATE_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "version": 2,
                "processed_emails": sorted(self._processed),
                "failed_attempts": self._failed,
                "dead_lettered": self._dead_lettered,
                "classification_history": self._history,
                "suggested_events": {
                    k: v.model_dump(mode="json") for k, v in self._suggested.items()
                },
                "auto_events": [e.model_dump(mode="json") for e in self._auto],
                "approvals": dict(self._approvals),
                "rejections": dict(self._rejections),
            }
            fd, tmp = tempfile.mkstemp(dir=config.STATE_FILE_PATH.parent, suffix=".tmp")
            try:
                with open(fd, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, indent=2, ensure_ascii=False)
                os.replace(tmp, config.STATE_FILE_PATH)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to save state: %s", exc)
            raise

    def load(self) -> None:
        if self._loaded:
            return
        if not config.STATE_FILE_PATH.exists():
            self._loaded = True
            return

        try:
            data = json.loads(config.STATE_FILE_PATH.read_text(encoding="utf-8"))
            self._processed = set(data.get("processed_emails", []))
            self._failed = dict(data.get("failed_attempts", {}))
            self._dead_lettered = dict(data.get("dead_lettered", {}))
            self._history = data.get("classification_history", [])
            self._suggested = {
                k: Event(**v) for k, v in data.get("suggested_events", {}).items()
            }
            self._auto = [Event(**v) for v in data.get("auto_events", [])]
            self._approvals = Counter(data.get("approvals", {}))
            self._rejections = Counter(data.get("rejections", {}))
            logger.info(
                "State loaded: %d processed, %d suggested, %d auto, %d dead-lettered",
                len(self._processed),
                len(self._suggested),
                len(self._auto),
                len(self._dead_lettered),
            )
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            # Corrupt state must not prevent startup; an empty store is recoverable.
            logger.error("Could not load state (%s); starting empty", exc)
        finally:
            self._loaded = True


# ---------------------------------------------------------------------------
# Module-level convenience API
# ---------------------------------------------------------------------------


def add_processed_email(email_id: str) -> None:
    StateStore.get_instance().add_processed_email(email_id)


def is_processed(email_id: str) -> bool:
    return StateStore.get_instance().is_processed(email_id)


def get_processed_emails() -> Set[str]:
    return StateStore.get_instance().get_processed_emails()


def record_failure(email_id: str, error: str) -> int:
    return StateStore.get_instance().record_failure(email_id, error)


def is_dead_lettered(email_id: str) -> bool:
    return StateStore.get_instance().is_dead_lettered(email_id)


def get_dead_letters() -> Dict[str, str]:
    return StateStore.get_instance().get_dead_letters()


def add_classification_history(
    email_id: str,
    classification: Classification,
    subject: str = "",
    trace: Optional[List[dict]] = None,
) -> None:
    StateStore.get_instance().add_classification_history(
        email_id, classification, subject, trace
    )


def get_classification_history(limit: int = 100) -> List[dict]:
    return StateStore.get_instance().get_classification_history(limit)


def add_suggested_event(event: Event) -> str:
    return StateStore.get_instance().add_suggested_event(event)


def get_suggested_events() -> List[Event]:
    return StateStore.get_instance().get_suggested_events()


def get_suggested_event(event_id: str) -> Optional[Event]:
    return StateStore.get_instance().get_suggested_event(event_id)


def remove_suggested_event(event_id: str) -> Optional[Event]:
    return StateStore.get_instance().remove_suggested_event(event_id)


def add_auto_event(event: Event) -> None:
    StateStore.get_instance().add_auto_event(event)


def get_auto_events(limit: int = 50) -> List[Event]:
    return StateStore.get_instance().get_auto_events(limit)


def record_approval(event: Event) -> None:
    StateStore.get_instance().record_approval(event)


def record_rejection(event: Event) -> None:
    StateStore.get_instance().record_rejection(event)


def get_preferences() -> Dict[str, Any]:
    return StateStore.get_instance().get_preferences()


def reset(keep_preferences: bool = True) -> None:
    StateStore.get_instance().reset(keep_preferences=keep_preferences)


def save() -> None:
    StateStore.get_instance().save()


def load() -> None:
    StateStore.get_instance().load()
