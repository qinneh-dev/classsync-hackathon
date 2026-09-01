"""
Storage layer for ClassSync backend.

This package provides persistent storage for:
- OAuth tokens (encrypted)
- Application state (processed emails, classification history, events)
"""

from backend.storage.token_store import save_tokens, load_tokens, delete_tokens
from backend.storage.state_store import (
    add_processed_email,
    is_processed,
    get_processed_emails,
    add_classification_history,
    get_classification_history,
    add_suggested_event,
    get_suggested_events,
    remove_suggested_event,
    add_auto_event,
    get_auto_events,
)

__all__ = [
    # Token storage
    "save_tokens",
    "load_tokens",
    "delete_tokens",
    # State storage
    "add_processed_email",
    "is_processed",
    "get_processed_emails",
    "add_classification_history",
    "get_classification_history",
    "add_suggested_event",
    "get_suggested_events",
    "remove_suggested_event",
    "add_auto_event",
    "get_auto_events",
]
