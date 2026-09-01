"""
ClassSync agent on Amazon Bedrock AgentCore Runtime.

The AgentCore SDK serves the runtime contract (POST /invocations, GET /ping on
port 8080); this module supplies the entrypoint behind it.

Scope: this runtime is the classification brain. It reasons over one email,
calling tools on its own initiative to resolve relative dates and institutional
deadlines, and returns a validated structured decision. Reading Gmail and writing
Google Calendar stay in the local ClassSync backend, which already holds the
student's OAuth grant — the alternative would put a long-lived refresh token for
someone's mailbox in the cloud to buy capability the backend already has.

Everything the deployed agent needs lives under this directory, because CodeZip
packages only ``codeLocation``.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent

from classsync.prompts import CLASSIFICATION_SYSTEM_PROMPT
from classsync.schemas import (
    CategoryEnum,
    Classification,
    ContractViolation,
    validate,
)
from classsync.tools import CORE_TOOLS, get_trace, reset_trace
from memory.session import get_memory_session_manager
from model.load import load_model

app = BedrockAgentCoreApp()
log = app.logger

logging.getLogger("strands").setLevel(logging.WARNING)

MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "")

# Agents are cached per session+actor so AgentCore Memory can accumulate
# preferences across turns instead of starting cold on every request.
_agents: dict[str, Agent] = {}


def _get_agent(session_id: str, actor_id: str) -> Agent:
    key = f"{session_id}/{actor_id}"
    if key not in _agents:
        _agents[key] = Agent(
            model=load_model(),
            session_manager=get_memory_session_manager(session_id, actor_id),
            system_prompt=CLASSIFICATION_SYSTEM_PROMPT,
            tools=list(CORE_TOOLS),
        )
        log.info("Agent created for %s", key)
    return _agents[key]


def _build_prompt(payload: dict[str, Any]) -> str:
    """Accept the shapes callers actually send, including `agentcore invoke`."""
    for key in ("prompt", "inputText", "input", "text", "message"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    subject, body = payload.get("subject"), payload.get("body")
    if subject or body:
        sender = payload.get("sender") or "unknown@university.edu"
        received = payload.get("received") or datetime.now(timezone.utc).isoformat()
        return (
            f"From: {sender}\nReceived: {received}\n"
            f"Subject: {subject or '(no subject)'}\n\n{body or ''}"
        )

    raise ValueError(
        f"Payload needs 'prompt', or 'subject' and 'body'. Got keys: {sorted(payload)}"
    )


def _refusal(reason: str, trace: list, stop_reason: str, elapsed_ms: int) -> dict:
    """A guardrail stopping the turn is a legitimate outcome, not a crash."""
    return {
        "classification": Classification(
            category=CategoryEnum.irrelevant,
            confidence=1.0,
            reasoning=reason,
            event_details=None,
        ).model_dump(mode="json"),
        "trace": trace,
        "stop_reason": stop_reason,
        "refused": True,
        "elapsed_ms": elapsed_ms,
    }


@app.entrypoint
async def invoke(payload: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Classify one email.

    Returns the contract the ClassSync backend parses:
        {classification, trace, stop_reason, refused, elapsed_ms}
    On failure returns {error, detail} rather than a plausible-looking result,
    because a wrong calendar entry costs the student more than a visible error.
    """
    started = datetime.now(timezone.utc)
    payload = payload if isinstance(payload, dict) else {}

    session_id = getattr(context, "session_id", None) or "default-session"
    actor_id = getattr(context, "user_id", None) or payload.get("actor_id") or "default-user"
    email_id = payload.get("email_id", "runtime-request")

    try:
        prompt = _build_prompt(payload)
    except ValueError as exc:
        return {"error": "invalid_payload", "detail": str(exc)}

    # Preferences travel in the payload: the learned rejection history lives with
    # the backend, and this runtime is stateless between deployments.
    preferences = payload.get("preferences")
    if preferences:
        prompt += (
            "\n\n[Preferences on record for this student: "
            f"{json.dumps(preferences, ensure_ascii=False)}]"
        )

    reset_trace()

    try:
        result = await _get_agent(session_id, actor_id).invoke_async(
            prompt, structured_output_model=Classification
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("Invocation failed for %s", email_id)
        return {"error": "invocation_failed", "detail": str(exc)}

    trace = get_trace()
    stop_reason = getattr(result, "stop_reason", "") or ""
    elapsed_ms = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)

    if stop_reason in ("guardrail_intervened", "content_filtered"):
        log.warning("Guardrail stopped %s", email_id)
        return _refusal(
            "Blocked by a safety guardrail. ClassSync took no calendar action.",
            trace,
            stop_reason,
            elapsed_ms,
        )

    classification = getattr(result, "structured_output", None)
    if classification is None:
        return {
            "error": "no_structured_output",
            "detail": f"stop_reason={stop_reason}",
            "trace": trace,
        }

    try:
        classification = validate(classification, email_id)
    except ContractViolation as exc:
        # A schedulable category with no date is unusable. Surfaced, never
        # silently converted into a success as the original code did.
        return {"error": "contract_violation", "detail": str(exc), "trace": trace}

    log.info(
        "%s -> %s (%.2f) in %dms, %d tool call(s)",
        email_id,
        classification.category.value,
        classification.confidence,
        elapsed_ms,
        len(trace),
    )

    return {
        "classification": classification.model_dump(mode="json"),
        "trace": trace,
        "stop_reason": stop_reason,
        "refused": False,
        "elapsed_ms": elapsed_ms,
        "model_id": MODEL_ID or getattr(load_model(), "config", {}).get("model_id", ""),
    }


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", "8080")))
