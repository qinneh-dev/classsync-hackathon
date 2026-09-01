"""
Pydantic models for ClassSync.

Identity rule, previously violated across the codebase:
  * ``Event.id``                 is always the internal ClassSync UUID.
  * ``Event.calendar_event_id``  is always the Google Calendar event id.
Never interchange them. Endpoints that talk to Google use the latter; endpoints
that talk to the UI use the former.
"""

from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

# The classification contract is owned by the agent package so the deployed
# runtime carries it inside its CodeZip bundle. Re-exported here for the many
# backend modules that import these names from `backend.models.schemas`.
from classsync.schemas import (  # noqa: F401
    SCHEDULABLE,
    CategoryEnum,
    Classification,
    ContractViolation,
    EventDetails,
    validate as validate_classification,
)


class StatusEnum(str, Enum):
    """Lifecycle of a ClassSync event."""

    auto_added = "auto_added"
    suggested = "suggested"
    rejected = "rejected"
    failed = "failed"


class CalendarWriteStatus(str, Enum):
    """Outcome of a Google Calendar write.

    Replaces the previous ``""`` / ``"DUPLICATE"`` string sentinels, where
    ``"DUPLICATE"`` was truthy and therefore stored as if it were a real
    Google event id.
    """

    created = "created"
    duplicate = "duplicate"
    failed = "failed"
    unauthenticated = "unauthenticated"


class Email(BaseModel):
    """An email message from Gmail."""

    id: str
    subject: str
    sender: str
    body: str
    html_body: Optional[str] = None
    received_date: datetime
    is_read: bool
    labels: List[str] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)




class Event(BaseModel):
    """A ClassSync-tracked calendar event."""

    id: str
    """Internal ClassSync UUID."""

    calendar_event_id: Optional[str] = None
    """Google Calendar event id, once written. None while pending approval."""

    email_id: str
    title: str
    event_type: str
    start_time: datetime
    end_time: Optional[datetime] = None
    description: Optional[str] = None
    location: Optional[str] = None
    all_day: bool = False
    status: StatusEnum
    confidence: float = 1.0
    reasoning: str = ""
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class OAuthTokens(BaseModel):
    """Google OAuth 2.0 tokens, persisted encrypted."""

    access_token: str
    refresh_token: Optional[str] = None
    token_uri: str
    client_id: str
    client_secret: str
    scopes: List[str] = Field(default_factory=list)
    expiry: Optional[datetime] = None
    email: Optional[str] = None
    """Connected Google account address. Populated from the userinfo scope so
    the UI can show which mailbox is linked. Previously read but never set."""

    model_config = ConfigDict(from_attributes=True)


class ClassificationRequest(BaseModel):
    """Body for POST /api/emails/classify."""

    email_id: str
    subject: str
    body: str
    sender: Optional[str] = None


class AgentInvocation(BaseModel):
    """One tool call the agent made, surfaced to the UI activity panel.

    This is what makes autonomous reasoning visible rather than merely asserted,
    which matters for demonstrating agentic depth.
    """

    tool: str
    detail: str = ""
    at: datetime
