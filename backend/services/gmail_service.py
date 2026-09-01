"""
Gmail integration.

Every error path previously returned an empty list, which made "not signed in",
"quota exhausted", and "your inbox is empty" indistinguishable — the UI showed a
blank inbox and no explanation. Reads now return a ``GmailResult`` carrying an
explicit status so the caller, and ultimately the student, is told what happened.
"""

from __future__ import annotations

import base64
import html as html_lib
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from enum import Enum
from typing import List, Optional

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from backend.config import EMAIL_FETCH_LIMIT
from backend.models.schemas import Email
from backend.services import oauth_service

logger = logging.getLogger(__name__)

_service = None
_service_token: str = ""


class GmailStatus(str, Enum):
    ok = "ok"
    unauthenticated = "unauthenticated"
    quota_exceeded = "quota_exceeded"
    error = "error"


@dataclass
class GmailResult:
    """Outcome of a Gmail read."""

    status: GmailStatus
    emails: List[Email] = field(default_factory=list)
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.status is GmailStatus.ok

    def message(self) -> str:
        """User-facing explanation, keyed for the bilingual UI."""
        return {
            GmailStatus.ok: "ok",
            GmailStatus.unauthenticated: "gmail_not_connected",
            GmailStatus.quota_exceeded: "gmail_quota_exceeded",
            GmailStatus.error: "gmail_error",
        }[self.status]


def _get_service():
    """Cached Gmail client, rebuilt only when the access token changes."""
    global _service, _service_token
    credentials = oauth_service.get_valid_credentials()
    if not credentials:
        return None
    token = credentials.token or ""
    if _service is not None and token == _service_token:
        return _service
    _service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
    _service_token = token
    return _service


def _classify_http_error(exc: HttpError) -> GmailStatus:
    status = getattr(exc.resp, "status", 0)
    if status in (401, 403):
        # 403 is ambiguous: it covers both quota and permission. Distinguish on body.
        if "quota" in str(exc).lower() or "rate" in str(exc).lower():
            return GmailStatus.quota_exceeded
        return GmailStatus.unauthenticated
    if status == 429:
        return GmailStatus.quota_exceeded
    return GmailStatus.error


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def get_connected_email() -> Optional[str]:
    """Address of the connected Google account, or None."""
    service = _get_service()
    if not service:
        return None
    try:
        profile = service.users().getProfile(userId="me").execute()
        return profile.get("emailAddress")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read Gmail profile: %s", exc)
        return None


def fetch_emails(limit: int = EMAIL_FETCH_LIMIT, days: Optional[int] = None) -> GmailResult:
    """Fetch recent inbox messages as metadata, in a single batched request."""
    from backend import demo
    if demo.enabled():
        return GmailResult(status=GmailStatus.ok, emails=demo.fixture_emails()[:limit])
    service = _get_service()
    if not service:
        return GmailResult(status=GmailStatus.unauthenticated, error="Google not connected")

    list_kwargs: dict = {"userId": "me", "labelIds": ["INBOX"], "maxResults": max(1, limit)}
    if days:
        after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y/%m/%d")
        list_kwargs["q"] = f"after:{after}"

    try:
        listing = service.users().messages().list(**list_kwargs).execute()
    except HttpError as exc:
        status = _classify_http_error(exc)
        logger.error("Gmail list failed (%s): %s", status.value, exc)
        return GmailResult(status=status, error=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.error("Gmail list failed: %s", exc)
        return GmailResult(status=GmailStatus.error, error=str(exc))

    messages = listing.get("messages", [])
    if not messages:
        return GmailResult(status=GmailStatus.ok, emails=[])

    emails: List[Email] = []
    errors: List[str] = []

    def _callback(request_id, response, exception):
        if exception is not None:
            errors.append(str(exception))
            return
        parsed = _parse_metadata(response)
        if parsed:
            emails.append(parsed)

    try:
        batch = service.new_batch_http_request(callback=_callback)
        for msg in messages:
            batch.add(
                service.users().messages().get(
                    userId="me",
                    id=msg["id"],
                    format="metadata",
                    metadataHeaders=["Subject", "From", "Date"],
                )
            )
        batch.execute()
    except HttpError as exc:
        status = _classify_http_error(exc)
        return GmailResult(status=status, emails=emails, error=str(exc))
    except Exception as exc:  # noqa: BLE001
        return GmailResult(status=GmailStatus.error, emails=emails, error=str(exc))

    emails.sort(key=lambda e: e.received_date, reverse=True)
    if errors and not emails:
        return GmailResult(status=GmailStatus.error, error="; ".join(errors[:3]))

    logger.info("Fetched %d emails", len(emails))
    return GmailResult(status=GmailStatus.ok, emails=emails)


def get_email_by_id(email_id: str) -> Optional[Email]:
    """Fetch one message with its full body."""
    from backend import demo
    if demo.enabled():
        return demo.fixture_email(email_id)
    service = _get_service()
    if not service:
        return None
    try:
        message = service.users().messages().get(
            userId="me", id=email_id, format="full"
        ).execute()
        return _parse_full(message)
    except HttpError as exc:
        logger.error("Gmail get %s failed: %s", email_id, exc)
        return None
    except Exception as exc:  # noqa: BLE001
        logger.error("Gmail get %s failed: %s", email_id, exc)
        return None


def mark_as_read(email_id: str) -> bool:
    """Remove the UNREAD label."""
    service = _get_service()
    if not service:
        return False
    try:
        service.users().messages().modify(
            userId="me", id=email_id, body={"removeLabelIds": ["UNREAD"]}
        ).execute()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not mark %s read: %s", email_id, exc)
        return False


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _header(headers: List[dict], name: str) -> Optional[str]:
    target = name.casefold()
    for header in headers:
        if header.get("name", "").casefold() == target:
            return header.get("value")
    return None


def _received(date_str: Optional[str]) -> datetime:
    if date_str:
        try:
            return parsedate_to_datetime(date_str)
        except (TypeError, ValueError):
            pass
    return datetime.now(timezone.utc)


def _parse_metadata(message: dict) -> Optional[Email]:
    """Metadata-format message -> Email, using the snippet as a body preview."""
    try:
        headers = message.get("payload", {}).get("headers", [])
        labels = message.get("labelIds", [])
        return Email(
            id=message["id"],
            subject=_header(headers, "Subject") or "(No subject)",
            sender=_header(headers, "From") or "(Unknown sender)",
            body=html_lib.unescape(message.get("snippet", "")),
            received_date=_received(_header(headers, "Date")),
            is_read="UNREAD" not in labels,
            labels=labels,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not parse metadata message: %s", exc)
        return None


def _parse_full(message: dict) -> Optional[Email]:
    """Full-format message -> Email with plain text and HTML bodies."""
    try:
        headers = message.get("payload", {}).get("headers", [])
        labels = message.get("labelIds", [])
        return Email(
            id=message["id"],
            subject=_header(headers, "Subject") or "(No subject)",
            sender=_header(headers, "From") or "(Unknown sender)",
            body=parse_email_body(message) or html_lib.unescape(message.get("snippet", "")),
            html_body=_find_part(message.get("payload", {}), "text/html"),
            received_date=_received(_header(headers, "Date")),
            is_read="UNREAD" not in labels,
            labels=labels,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Could not parse full message: %s", exc)
        return None


def _decode(data: str) -> str:
    try:
        return base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
    except Exception:  # noqa: BLE001
        return ""


def _find_part(payload: dict, mime_type: str) -> Optional[str]:
    """Depth-first search of a MIME tree for the first part of a given type."""
    if payload.get("mimeType") == mime_type:
        data = payload.get("body", {}).get("data")
        if data:
            return _decode(data)
    for part in payload.get("parts", []) or []:
        found = _find_part(part, mime_type)
        if found:
            return found
    return None


def parse_email_body(message: dict) -> str:
    """Best-effort plain text body, preferring text/plain over stripped HTML."""
    payload = message.get("payload", {})

    plain = _find_part(payload, "text/plain")
    if plain:
        return plain.strip()

    html = _find_part(payload, "text/html")
    if html:
        return strip_html(html)

    data = payload.get("body", {}).get("data")
    if data:
        return _decode(data).strip()

    return ""


def strip_html(html: str) -> str:
    """Convert HTML email into readable plain text.

    Deliberately simple: emails are messy and a full parser is overkill when the
    goal is only to give the model clean text to reason over.
    """
    text = re.sub(r"<(style|script|head)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(
        r"</?(p|div|h[1-6]|tr|table|section|article|header|footer|ul|ol)\b[^>]*>",
        "\n\n",
        text,
        flags=re.I,
    )
    text = re.sub(r"<li\b[^>]*>", "\n- ", text, flags=re.I)

    def _link(match: re.Match) -> str:
        href = match.group(1)
        label = re.sub(r"<[^>]+>", "", match.group(2)).strip()
        if not label or label == href or href.startswith("mailto:"):
            return label or href.replace("mailto:", "")
        return f"{label} ({href})"

    text = re.sub(
        r'<a\b[^>]*href=["\']([^"\']*)["\'][^>]*>(.*?)</a>', _link, text, flags=re.S | re.I
    )
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)

    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.split("\n")]
    out: List[str] = []
    blanks = 0
    for line in lines:
        if line:
            blanks = 0
            out.append(line)
        else:
            blanks += 1
            if blanks <= 1:
                out.append("")
    return "\n".join(out).strip()
