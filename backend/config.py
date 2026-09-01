"""
ClassSync backend configuration.

Single source of truth for paths, constants, and environment overrides.

Region note: the AWS Agentic AI Hackathon runs in us-west-2, because Bedrock
(with the workshop's models), Bedrock AgentCore, and S3 Vectors are available
together only there. Do not change this without checking model availability.
"""

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------

SERVER_HOST: str = os.environ.get("CLASSSYNC_HOST", "127.0.0.1")
"""Backend bind address. Loopback by default; the API is unauthenticated locally."""

SERVER_PORT: int = int(os.environ.get("CLASSSYNC_PORT", "8642"))
"""Backend server port."""

API_BASE_PATH: str = "/api"
"""Base path for all API endpoints."""

# Origins permitted by CORS. Explicit list, never "*", because the API carries
# Google-delegated authority over the user's mailbox and calendar.
ALLOWED_ORIGINS: list[str] = [
    o.strip()
    for o in os.environ.get(
        "CLASSSYNC_ALLOWED_ORIGINS",
        f"http://localhost:{SERVER_PORT},http://127.0.0.1:{SERVER_PORT},"
        "http://localhost:8080,http://127.0.0.1:8080",
    ).split(",")
    if o.strip()
]

# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

APP_NAME: str = "ClassSync"

_DEFAULT_APP_DIR = Path.home() / "Library" / "Application Support" / APP_NAME
APP_DATA_DIR: Path = Path(os.environ.get("CLASSSYNC_DATA_DIR", str(_DEFAULT_APP_DIR)))
"""Where tokens and state live. Override with CLASSSYNC_DATA_DIR."""

try:
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    pass

TOKEN_FILE_PATH: Path = APP_DATA_DIR / "tokens.json"
STATE_FILE_PATH: Path = APP_DATA_DIR / "state.json"

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
WEB_DIR: Path = PROJECT_ROOT / "web"
"""Static bilingual web UI served by the backend."""

CLIENT_SECRET_PATH: Path = Path(
    os.environ.get("CLASSSYNC_CLIENT_SECRET", str(Path(__file__).parent / "client_secret.json"))
)

# ---------------------------------------------------------------------------
# Google OAuth
# ---------------------------------------------------------------------------

OAUTH_REDIRECT_URI: str = os.environ.get(
    "CLASSSYNC_REDIRECT_URI",
    f"http://localhost:{SERVER_PORT}/auth/google/callback",
)
"""Must match the Authorized redirect URI in Google Cloud Console exactly."""

GOOGLE_GMAIL_MODIFY_SCOPE: str = "https://www.googleapis.com/auth/gmail.modify"
"""Read the inbox and mark processed mail as read."""

GOOGLE_CALENDAR_SCOPE: str = "https://www.googleapis.com/auth/calendar"
"""Create, list, and delete calendar events."""

GOOGLE_USERINFO_SCOPE: str = "https://www.googleapis.com/auth/userinfo.email"
"""Identify which account is connected, so the UI can display it."""

GOOGLE_SCOPES: list[str] = [
    GOOGLE_GMAIL_MODIFY_SCOPE,
    GOOGLE_CALENDAR_SCOPE,
    GOOGLE_USERINFO_SCOPE,
]

# ---------------------------------------------------------------------------
# AWS / Bedrock / AgentCore
# ---------------------------------------------------------------------------

AWS_REGION: str = os.environ.get("AWS_REGION", "us-west-2")
"""Hackathon region. Bedrock + AgentCore + S3 Vectors co-located here."""

BEDROCK_MODEL_ID: str = os.environ.get(
    "BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-4-5-20250929-v1:0"
)
"""Cross-region inference profile for Claude Sonnet 4.5.

Sonnet rather than Haiku because classification accuracy is the product. The
hard cases here are relative-date resolution ("due next Thursday" near a month
boundary), distinguishing graded coursework from an optional seminar, and reading
mixed Arabic/English mail — all of which reward a stronger model. Sonnet costs
roughly 3x Haiku per token, but at a few dozen emails a day that is cents, and a
missed deadline costs the student far more.

Overridable via BEDROCK_MODEL_ID, because which models are authorized varies by
account. Verified AUTHORIZED in us-west-2 for this deployment."""

BEDROCK_GUARDRAIL_ID: str | None = os.environ.get("BEDROCK_GUARDRAIL_ID") or None
BEDROCK_GUARDRAIL_VERSION: str = os.environ.get("BEDROCK_GUARDRAIL_VERSION", "DRAFT")
"""Optional Bedrock Guardrail. When set, applied to every model call."""

AGENTCORE_RUNTIME_ARN: str | None = os.environ.get("AGENTCORE_RUNTIME_ARN") or None
"""When set, classification is delegated to the deployed AgentCore Runtime
instead of running the Strands agent in-process."""

AGENTCORE_MEMORY_ID: str | None = os.environ.get("AGENTCORE_MEMORY_ID") or None
"""AgentCore Memory store for cross-session preference learning."""

# ---------------------------------------------------------------------------
# Behaviour
# ---------------------------------------------------------------------------

POLL_INTERVAL_SECONDS: int = int(os.environ.get("CLASSSYNC_POLL_INTERVAL", "120"))
"""Seconds between Gmail polling cycles."""

USER_TIMEZONE: str = os.environ.get("CLASSSYNC_TIMEZONE", "Asia/Riyadh")
"""User's local timezone. Drives relative-date resolution and event creation.
Defaults to Riyadh: this is built for Saudi universities."""

EMAIL_FETCH_LIMIT: int = int(os.environ.get("CLASSSYNC_FETCH_LIMIT", "25"))
"""Emails fetched per polling cycle."""

MAX_CONCURRENT_CLASSIFICATIONS: int = int(
    os.environ.get("CLASSSYNC_MAX_CONCURRENCY", "4")
)
"""Bound on simultaneous model calls, to avoid Bedrock throttling."""

MAX_CLASSIFY_ATTEMPTS: int = int(os.environ.get("CLASSSYNC_MAX_ATTEMPTS", "3"))
"""Attempts per email before it is dead-lettered. Prevents an unclassifiable
email from being retried forever and burning tokens every cycle."""

CONFIDENCE_AUTO_ADD_THRESHOLD: float = float(
    os.environ.get("CLASSSYNC_AUTO_ADD_THRESHOLD", "0.75")
)
"""An academic deadline below this confidence is downgraded to a suggestion
rather than silently written to the calendar. Writing to someone's calendar
unprompted is the highest-trust action this system takes, so it requires
conviction."""
