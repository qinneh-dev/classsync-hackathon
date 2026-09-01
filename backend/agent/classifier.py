"""
Email classification via the Strands Agents SDK on Amazon Bedrock.

What changed and why
--------------------
The previous implementation had two execution paths. One called a "harness" API
and parsed the reply by searching the text for category keywords, always
returning ``event_details=None`` — so no email ever produced a calendar event.
The other relied on a ``ContextVar`` written inside a tool, which does not
propagate out of a child context, so the caller usually saw nothing and raised.

Both are gone. There is now a single path, and the result arrives as validated
structured output. If the model cannot produce a valid ``Classification``, that
is an error and it is raised, never silently converted into a success.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from strands import Agent
from strands.models import BedrockModel

from backend.agent import tools as agent_tools
from backend.agent.prompts import CLASSIFICATION_SYSTEM_PROMPT
from backend.config import (
    AGENTCORE_RUNTIME_ARN,
    AWS_REGION,
    BEDROCK_GUARDRAIL_ID,
    BEDROCK_GUARDRAIL_VERSION,
    BEDROCK_MODEL_ID,
)
from backend.models.schemas import (
    CategoryEnum,
    Classification,
    ContractViolation,
    Email,
    validate_classification,
)

logger = logging.getLogger(__name__)


class ClassificationError(RuntimeError):
    """Raised when an email could not be classified. Callers decide whether to
    retry; nothing downstream is allowed to treat this as a success."""


@dataclass
class ClassifyOutcome:
    """A classification plus the evidence of how the agent reached it."""

    classification: Classification
    trace: list[dict[str, Any]] = field(default_factory=list)
    stop_reason: str = ""
    refused: bool = False

    @property
    def tool_call_count(self) -> int:
        return len(self.trace)


# ---------------------------------------------------------------------------
# Agent construction
# ---------------------------------------------------------------------------

_agent: Optional[Agent] = None


def _build_model() -> BedrockModel:
    kwargs: dict[str, Any] = {
        "model_id": BEDROCK_MODEL_ID,
        "region_name": AWS_REGION,
        # Classification wants consistency, not creativity.
        "temperature": 0.0,
    }
    if BEDROCK_GUARDRAIL_ID:
        kwargs["guardrail_id"] = BEDROCK_GUARDRAIL_ID
        kwargs["guardrail_version"] = BEDROCK_GUARDRAIL_VERSION
        logger.info("Bedrock guardrail %s applied", BEDROCK_GUARDRAIL_ID)
    return BedrockModel(**kwargs)


_model = None


def _shared_model():
    """The Bedrock client is reusable across agents, so build it once."""
    global _model
    if _model is None:
        logger.info(
            "Initialising Bedrock model (model=%s region=%s)", BEDROCK_MODEL_ID, AWS_REGION
        )
        _model = _build_model()
    return _model


def get_agent() -> Agent:
    """Return a fresh Strands agent for a single classification.

    Deliberately not cached. A Strands ``Agent`` owns conversation state and
    rejects overlapping calls with "Agent is already processing a request", and
    the poller classifies up to MAX_CONCURRENT_CLASSIFICATIONS emails at once. A
    shared instance therefore fails every request but the first.

    Construction is cheap because the expensive part, the Bedrock client, is
    shared. Each email is an independent judgement with no history to carry, so
    per-call agents cost nothing conceptually either.
    """
    return Agent(
        model=_shared_model(),
        system_prompt=CLASSIFICATION_SYSTEM_PROMPT,
        tools=list(agent_tools.LOCAL_TOOLS),
    )


def reset_agent() -> None:
    """Drop the cached agent. Used by tests and after a config change."""
    global _agent
    _agent = None


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------

# Long bodies waste tokens and bury the signal. Deadlines live near the top of
# an email; footers and unsubscribe blocks do not.
_MAX_BODY_CHARS = 4000


def _build_prompt(email: Email) -> str:
    body = (email.body or "").strip()
    if len(body) > _MAX_BODY_CHARS:
        body = body[:_MAX_BODY_CHARS] + "\n[...truncated...]"
    return (
        f"From: {email.sender}\n"
        f"Received: {email.received_date.isoformat()}\n"
        f"Subject: {email.subject}\n\n"
        f"{body}"
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def classify(email: Email) -> ClassifyOutcome:
    """Classify one email.

    Raises:
        ClassificationError: if the model returned nothing usable. The caller is
            responsible for retry and dead-lettering.
    """
    if AGENTCORE_RUNTIME_ARN:
        return await _classify_via_runtime(email)
    return await _classify_local(email)


async def _classify_local(email: Email) -> ClassifyOutcome:
    """Run the Strands agent in this process against Bedrock."""
    agent_tools.reset_trace()
    prompt = _build_prompt(email)

    logger.info("Classifying %s: %s", email.id, email.subject[:80])

    try:
        result = await get_agent().invoke_async(
            prompt, structured_output_model=Classification
        )
    except Exception as exc:  # noqa: BLE001 - surfaced to caller with context
        raise ClassificationError(
            f"Model invocation failed for email {email.id}: {exc}"
        ) from exc

    stop_reason = getattr(result, "stop_reason", "") or ""
    trace = agent_tools.get_trace()

    # A guardrail stopping the turn is a legitimate outcome, not a bug. Record it
    # as a refusal rather than pretending the email was merely uninteresting.
    if stop_reason in ("guardrail_intervened", "content_filtered"):
        logger.warning("Guardrail intervened on email %s", email.id)
        return ClassifyOutcome(
            classification=Classification(
                category=CategoryEnum.irrelevant,
                confidence=1.0,
                reasoning=(
                    "This email was blocked by a safety guardrail, so ClassSync "
                    "took no calendar action on it."
                ),
                event_details=None,
            ),
            trace=trace,
            stop_reason=stop_reason,
            refused=True,
        )

    classification = getattr(result, "structured_output", None)
    if classification is None:
        raise ClassificationError(
            f"Agent returned no structured output for email {email.id} "
            f"(stop_reason={stop_reason!r}, text={str(result)[:300]!r})"
        )

    classification = _validate(classification, email.id)

    logger.info(
        "%s -> %s (confidence %.2f, %d tool call%s)",
        email.id,
        classification.category.value,
        classification.confidence,
        len(trace),
        "" if len(trace) == 1 else "s",
    )
    return ClassifyOutcome(
        classification=classification, trace=trace, stop_reason=stop_reason
    )


async def _classify_via_runtime(email: Email) -> ClassifyOutcome:
    """Delegate to the agent deployed on AgentCore Runtime."""
    import asyncio

    import boto3

    def _invoke() -> dict:
        client = boto3.client("bedrock-agentcore", region_name=AWS_REGION)
        payload = json.dumps(
            {
                "prompt": _build_prompt(email),
                "email_id": email.id,
            }
        ).encode("utf-8")
        response = client.invoke_agent_runtime(
            agentRuntimeArn=AGENTCORE_RUNTIME_ARN,
            runtimeSessionId=f"classsync-{uuid.uuid4()}",
            payload=payload,
        )
        raw = response["response"].read()
        return json.loads(raw.decode("utf-8"))

    try:
        body = await asyncio.to_thread(_invoke)
    except Exception as exc:  # noqa: BLE001
        raise ClassificationError(
            f"AgentCore Runtime invocation failed for email {email.id}: {exc}"
        ) from exc

    if "classification" not in body:
        raise ClassificationError(
            f"AgentCore Runtime returned no classification for {email.id}: "
            f"{json.dumps(body)[:300]}"
        )

    classification = _validate(Classification(**body["classification"]), email.id)
    return ClassifyOutcome(
        classification=classification,
        trace=body.get("trace", []),
        stop_reason=body.get("stop_reason", ""),
        refused=bool(body.get("refused", False)),
    )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _validate(classification: Classification, email_id: str) -> Classification:
    """Delegate to the shared contract validator in ``classsync.schemas``.

    Kept as a named function because the tests target it directly, and it
    translates ``ContractViolation`` into ``ClassificationError`` so callers have
    one exception type to handle for "this email could not be classified".
    """
    try:
        return validate_classification(classification, email_id)
    except ContractViolation as exc:
        raise ClassificationError(str(exc)) from exc
