"""
ClassSync HTTP API.

Route handlers stay thin: they validate input, delegate to a service, and shape a
response. Business rules live in ``event_handler``; Google calls live in the
service modules.

Two notable fixes: handlers no longer reach into ``state_store`` private
attributes to clear state (they call ``reset()``), and the connected account
address is read from a field that is actually populated.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from backend.agent.classifier import ClassificationError, classify
from backend.config import POLL_INTERVAL_SECONDS, USER_TIMEZONE
from backend.models.schemas import Email
from backend.services import calendar_service, gmail_service, oauth_service, poller
from backend.services.event_handler import (
    approve_suggested_event,
    handle_classification,
    reject_suggested_event,
)
from backend.storage import state_store

logger = logging.getLogger(__name__)


def _error(message: str, status: int = 500, code: str = "error") -> JSONResponse:
    """Uniform error envelope. ``code`` is a stable key the bilingual UI
    translates; ``message`` is for logs and developers."""
    return JSONResponse({"error": code, "detail": message}, status_code=status)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


async def status(request: Request) -> JSONResponse:
    """GET /api/status"""
    return JSONResponse(
        {
            "status": "healthy",
            "version": "2.0.0",
            "polling": poller.is_running(),
            "poll_interval_seconds": POLL_INTERVAL_SECONDS,
            "timezone": USER_TIMEZONE,
            "authenticated": oauth_service.is_authenticated(),
        }
    )


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


async def auth_status(request: Request) -> JSONResponse:
    """GET /api/auth/status"""
    try:
        from backend import demo
        if demo.enabled():
            # Demo mode stands in for the Google grant so the UI is not gated
            # behind a consent screen mid-demonstration.
            return JSONResponse({"authenticated": True, "email": "nouf@kfupm.edu.sa (demo)"})
        authenticated = oauth_service.is_authenticated()
        return JSONResponse(
            {
                "authenticated": authenticated,
                "email": oauth_service.get_account_email() if authenticated else None,
            }
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Auth status check failed: %s", exc)
        return _error(str(exc), 500, "auth_status_failed")


async def auth_url(request: Request) -> JSONResponse:
    """GET /api/auth/url"""
    try:
        return JSONResponse({"auth_url": oauth_service.get_authorization_url()})
    except FileNotFoundError as exc:
        logger.error("%s", exc)
        return _error(str(exc), 500, "client_secret_missing")
    except ValueError as exc:
        return _error(str(exc), 500, "oauth_config_invalid")
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), 500, "auth_url_failed")


async def auth_callback(request: Request) -> JSONResponse:
    """POST /api/auth/callback"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return _error("Body must be JSON", 400, "invalid_body")

    code = (body or {}).get("code")
    if not code:
        return _error("Missing 'code'", 400, "missing_code")

    try:
        tokens = oauth_service.exchange_code_for_tokens(code)
    except ValueError as exc:
        return _error(str(exc), 400, "invalid_code")
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), 500, "token_exchange_failed")

    # A new sign-in may be a different account, so per-account state is cleared.
    # Learned preferences are kept deliberately: they describe the person using
    # the app, and re-earning them is slow.
    state_store.reset(keep_preferences=True)
    return JSONResponse({"success": True, "email": tokens.email})


async def auth_logout(request: Request) -> JSONResponse:
    """POST /api/auth/logout"""
    try:
        oauth_service.revoke_tokens()
        state_store.reset(keep_preferences=False)
        return JSONResponse({"success": True})
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), 500, "logout_failed")


_HTML_SHELL = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>ClassSync</title></head>
<body style="font-family:system-ui,sans-serif;background:#0A0E1A;color:#F8FAFC;
text-align:center;padding:60px">
<h2 style="color:{colour}">{heading}</h2><p>{body}</p>{script}</body></html>"""


async def auth_google_callback(request: Request) -> HTMLResponse:
    """GET /auth/google/callback — where Google redirects the browser."""
    import html as html_lib

    if error := request.query_params.get("error"):
        return HTMLResponse(
            _HTML_SHELL.format(
                colour="#FF3B30",
                heading="Authentication failed",
                body=f"Google returned: <code>{html_lib.escape(error)}</code>",
                script="",
            ),
            status_code=400,
        )

    code = request.query_params.get("code")
    if not code:
        return HTMLResponse(
            _HTML_SHELL.format(
                colour="#FF3B30",
                heading="Missing code",
                body="No authorization code was received.",
                script="",
            ),
            status_code=400,
        )

    try:
        tokens = oauth_service.exchange_code_for_tokens(code)
        state_store.reset(keep_preferences=True)
    except Exception as exc:  # noqa: BLE001
        logger.error("Callback exchange failed: %s", exc)
        return HTMLResponse(
            _HTML_SHELL.format(
                colour="#FF3B30",
                heading="Token exchange failed",
                body=html_lib.escape(str(exc)),
                script="",
            ),
            status_code=500,
        )

    return HTMLResponse(
        _HTML_SHELL.format(
            colour="#6366F1",
            heading="Signed in",
            body=f"Connected as {html_lib.escape(tokens.email or 'your account')}. "
            "You can close this tab.",
            script="<script>setTimeout(function(){window.close()},1500)</script>",
        )
    )


# ---------------------------------------------------------------------------
# Emails
# ---------------------------------------------------------------------------


def _int_param(request: Request, name: str, default: int) -> int:
    raw = request.query_params.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


async def list_emails(request: Request) -> JSONResponse:
    """GET /api/emails?limit=&days="""
    limit = _int_param(request, "limit", 25)
    days_raw = request.query_params.get("days")
    days = int(days_raw) if days_raw and days_raw.isdigit() else None

    result = await asyncio.to_thread(gmail_service.fetch_emails, limit, days)
    if not result.ok:
        code = result.message()
        http_status = 401 if code == "gmail_not_connected" else 502
        return _error(result.error or code, http_status, code)

    processed = state_store.get_processed_emails()
    return JSONResponse(
        {
            "emails": [
                {**e.model_dump(mode="json"), "processed": e.id in processed}
                for e in result.emails
            ]
        }
    )


async def get_email(request: Request) -> JSONResponse:
    """GET /api/emails/{email_id}"""
    email_id = request.path_params["email_id"]
    email = await asyncio.to_thread(gmail_service.get_email_by_id, email_id)
    if email is None:
        return _error(f"Email {email_id} not found", 404, "email_not_found")
    return JSONResponse(email.model_dump(mode="json"))


async def mark_email_read(request: Request) -> JSONResponse:
    """POST /api/emails/{email_id}/read"""
    email_id = request.path_params["email_id"]
    ok = await asyncio.to_thread(gmail_service.mark_as_read, email_id)
    return JSONResponse({"success": ok}, status_code=200 if ok else 502)


async def classify_email(request: Request) -> JSONResponse:
    """POST /api/emails/classify

    Accepts either an ``email_id`` to fetch from Gmail, or an inline
    subject/body pair. The inline form is what makes the demo reproducible
    without a live mailbox.
    """
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return _error("Body must be JSON", 400, "invalid_body")

    email_id = (body or {}).get("email_id")
    subject = (body or {}).get("subject")
    text = (body or {}).get("body")

    if email_id and not (subject and text):
        email = await asyncio.to_thread(gmail_service.get_email_by_id, email_id)
        if email is None:
            return _error(f"Email {email_id} not found", 404, "email_not_found")
    else:
        if not subject or not text:
            return _error(
                "Provide email_id, or both subject and body", 400, "missing_fields"
            )
        email = Email(
            id=email_id or f"inline-{datetime.now(timezone.utc).timestamp()}",
            subject=subject,
            body=text,
            sender=(body or {}).get("sender") or "unknown@example.com",
            received_date=datetime.now(timezone.utc),
            is_read=False,
            labels=["INBOX"],
        )

    try:
        outcome = await classify(email)
    except ClassificationError as exc:
        return _error(str(exc), 502, "classification_failed")

    result = await handle_classification(
        email.id,
        outcome.classification,
        subject=email.subject,
        trace=outcome.trace,
        context="api",
    )

    payload = {
        "classification": outcome.classification.model_dump(mode="json"),
        "trace": outcome.trace,
        "tool_calls": outcome.tool_call_count,
        "refused": outcome.refused,
        "result": result.to_dict(),
    }
    return JSONResponse(payload, status_code=200 if result.success else 502)


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


async def auto_events(request: Request) -> JSONResponse:
    """GET /api/events/auto"""
    events = state_store.get_auto_events(_int_param(request, "limit", 50))
    return JSONResponse({"events": [e.model_dump(mode="json") for e in events]})


async def suggested_events(request: Request) -> JSONResponse:
    """GET /api/events/suggested"""
    events = state_store.get_suggested_events()
    return JSONResponse({"events": [e.model_dump(mode="json") for e in events]})


async def approve_event(request: Request) -> JSONResponse:
    """POST /api/events/{event_id}/approve"""
    result = await approve_suggested_event(request.path_params["event_id"])
    if not result.success:
        code = 404 if result.action == "not_found" else 502
        return _error(result.error or result.action, code, result.action)
    return JSONResponse(result.to_dict())


async def reject_event(request: Request) -> JSONResponse:
    """POST /api/events/{event_id}/reject"""
    result = await reject_suggested_event(request.path_params["event_id"])
    if not result.success:
        return _error(result.error or result.action, 404, result.action)
    return JSONResponse(result.to_dict())


# ---------------------------------------------------------------------------
# Calendar
# ---------------------------------------------------------------------------


async def list_calendar(request: Request) -> JSONResponse:
    """GET /api/calendar?days=14"""
    days = _int_param(request, "days", 14)
    events = await asyncio.to_thread(calendar_service.list_upcoming_events, days)
    if events is None:
        return _error("Google Calendar is not connected", 401, "calendar_not_connected")
    return JSONResponse({"events": [e.model_dump(mode="json") for e in events]})


async def delete_calendar_event(request: Request) -> JSONResponse:
    """DELETE /api/calendar/{calendar_event_id}

    Takes a Google Calendar event id, not a ClassSync internal id.
    """
    calendar_event_id = request.path_params["calendar_event_id"]
    ok = await asyncio.to_thread(calendar_service.delete_event, calendar_event_id)
    return JSONResponse({"success": ok}, status_code=200 if ok else 502)


# ---------------------------------------------------------------------------
# History and diagnostics
# ---------------------------------------------------------------------------


async def history(request: Request) -> JSONResponse:
    """GET /api/history — classification decisions with their tool traces."""
    return JSONResponse(
        {
            "history": state_store.get_classification_history(
                _int_param(request, "limit", 50)
            ),
            "dead_letters": state_store.get_dead_letters(),
            "preferences": state_store.get_preferences(),
        }
    )


# ---------------------------------------------------------------------------
# Polling
# ---------------------------------------------------------------------------


async def polling_start(request: Request) -> JSONResponse:
    """POST /api/polling/start"""
    if poller.is_running():
        return JSONResponse({"success": True, "running": True, "already": True})
    poller.start_polling()
    return JSONResponse({"success": True, "running": True})


async def polling_stop(request: Request) -> JSONResponse:
    """POST /api/polling/stop"""
    poller.stop_polling()
    return JSONResponse({"success": True, "running": False})


async def polling_status(request: Request) -> JSONResponse:
    """GET /api/polling/status"""
    return JSONResponse(
        {"running": poller.is_running(), "interval_seconds": POLL_INTERVAL_SECONDS}
    )


async def polling_trigger(request: Request) -> JSONResponse:
    """POST /api/polling/trigger — run one cycle now and wait for it."""
    try:
        summary = await poller.poll_emails()
        return JSONResponse({"success": True, **summary})
    except Exception as exc:  # noqa: BLE001
        logger.error("Manual poll failed: %s", exc, exc_info=True)
        return _error(str(exc), 500, "poll_failed")


async def polling_reset(request: Request) -> JSONResponse:
    """POST /api/polling/reclassify — clear state, then re-run in the background."""
    state_store.reset(keep_preferences=True)

    task = asyncio.create_task(poller.poll_emails())

    def _log_failure(finished: asyncio.Task) -> None:
        if not finished.cancelled() and finished.exception():
            logger.error("Background reclassify failed: %s", finished.exception())

    task.add_done_callback(_log_failure)
    # Hold a reference so the task is not garbage collected mid-flight.
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    return JSONResponse({"success": True, "message": "Reclassification started"})


_background_tasks: set[asyncio.Task] = set()


async def polling_stream(request: Request) -> StreamingResponse:
    """GET /api/polling/stream — Server-Sent Events."""

    async def generator():
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        poller.add_sse_client(queue)
        try:
            # Prime the connection so proxies flush headers immediately.
            yield ": connected\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=25.0)
                except asyncio.TimeoutError:
                    # Comment frame keeps the connection alive through proxies.
                    yield ": keepalive\n\n"
                    continue
                yield f"event: {event.get('type', 'message')}\n"
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            poller.remove_sse_client(queue)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------------
# Route table
# ---------------------------------------------------------------------------

routes = [
    Route("/api/status", status, methods=["GET"]),
    # Auth
    Route("/api/auth/status", auth_status, methods=["GET"]),
    Route("/api/auth/url", auth_url, methods=["GET"]),
    Route("/api/auth/callback", auth_callback, methods=["POST"]),
    Route("/api/auth/logout", auth_logout, methods=["POST"]),
    Route("/auth/google/callback", auth_google_callback, methods=["GET"]),
    # Emails — literal paths must precede parameterised ones
    Route("/api/emails", list_emails, methods=["GET"]),
    Route("/api/emails/classify", classify_email, methods=["POST"]),
    Route("/api/emails/{email_id}/read", mark_email_read, methods=["POST"]),
    Route("/api/emails/{email_id}", get_email, methods=["GET"]),
    # Events
    Route("/api/events/auto", auto_events, methods=["GET"]),
    Route("/api/events/suggested", suggested_events, methods=["GET"]),
    Route("/api/events/{event_id}/approve", approve_event, methods=["POST"]),
    Route("/api/events/{event_id}/reject", reject_event, methods=["POST"]),
    # Calendar
    Route("/api/calendar", list_calendar, methods=["GET"]),
    Route("/api/calendar/{calendar_event_id}", delete_calendar_event, methods=["DELETE"]),
    # History
    Route("/api/history", history, methods=["GET"]),
    # Polling
    Route("/api/polling/start", polling_start, methods=["POST"]),
    Route("/api/polling/stop", polling_stop, methods=["POST"]),
    Route("/api/polling/status", polling_status, methods=["GET"]),
    Route("/api/polling/stream", polling_stream, methods=["GET"]),
    Route("/api/polling/trigger", polling_trigger, methods=["POST"]),
    Route("/api/polling/reclassify", polling_reset, methods=["POST"]),
]
