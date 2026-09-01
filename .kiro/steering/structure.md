---
inclusion: always
---

# ClassSync — repository structure

```
ClassSync/
├── app/ClassSyncAgent/          # AgentCore CodeZip payload — the deploy boundary
│   ├── main.py                  # @app.entrypoint, BedrockAgentCoreApp
│   ├── pyproject.toml           # dependencies the deployed runtime installs
│   ├── classsync/               # THE SHARED CLASSIFICATION CONTRACT
│   │   ├── schemas.py           # CategoryEnum, EventDetails, Classification, validate()
│   │   ├── prompts.py           # CLASSIFICATION_SYSTEM_PROMPT
│   │   ├── tools.py             # CORE_TOOLS: get_current_datetime, lookup_academic_calendar
│   │   └── data/
│   │       └── academic_calendar.json
│   ├── model/load.py            # BedrockModel for the deployed runtime
│   ├── memory/session.py        # AgentCoreMemorySessionManager wiring
│   ├── mcp_client/client.py     # Strands MCP client (streamable HTTP)
│   └── skills/fetcher.py
│
├── backend/                     # Local Starlette service. Holds the Google grant
│   ├── __init__.py              # PATH SHIM: puts app/ClassSyncAgent on sys.path
│   ├── config.py                # single source of truth for constants
│   ├── main.py                  # create_app(), CORS, lifespan, static mount
│   ├── api/routes.py            # the HTTP surface
│   ├── agent/
│   │   ├── classifier.py        # Strands agent + structured output; runtime delegation
│   │   ├── prompts.py           # re-export of classsync.prompts
│   │   └── tools.py             # LOCAL_TOOLS = CORE_TOOLS + Google/history tools
│   ├── models/schemas.py        # Email, Event, StatusEnum, CalendarWriteStatus
│   │                            #   + re-export of the classsync contract
│   ├── services/
│   │   ├── oauth_service.py     # Google OAuth 2.0
│   │   ├── gmail_service.py     # GmailResult / GmailStatus
│   │   ├── calendar_service.py  # CalendarWriteResult / CalendarWriteStatus
│   │   ├── event_handler.py     # action rules + confidence gate
│   │   └── poller.py            # APScheduler loop, bounded concurrency, SSE
│   └── storage/
│       ├── state_store.py       # processed / attempts / dead letters / preferences
│       └── token_store.py       # Fernet-encrypted OAuth tokens
│
├── agentcore/                   # npm @aws/agentcore CLI project (managedBy: CDK)
│   ├── agentcore.json           # runtimes, memories, strategies
│   ├── aws-targets.json
│   └── cdk/                     # generated CDK app + stack
│
├── deploy/                      # execution-role IAM policy; README is stale
├── infra/seed/                  # seed academic_calendar.json
├── web/                         # vanilla UI, no build step
│   ├── index.html
│   └── i18n.js                  # en + ar strings, keyed to backend error codes
├── tests/                       # 43 passing
└── .kiro/                       # steering + specs
```

## The one non-obvious constraint: the CodeZip boundary

AgentCore's CodeZip build packages **only** the directory named in
`codeLocation`. From `agentcore/agentcore.json`:

```json
"runtimes": [{
  "name": "ClassSyncAgent",
  "build": "CodeZip",
  "entrypoint": "main.py",
  "codeLocation": "app/ClassSyncAgent/",
  "runtimeVersion": "PYTHON_3_14"
}]
```

Everything the deployed agent needs at runtime must live under
`app/ClassSyncAgent/`. A sibling import such as `from backend.something import x`
resolves fine on a laptop and raises `ModuleNotFoundError` inside the deployed
container, where `backend/` was never uploaded.

That constraint dictates the layout of the classification contract.

## Why the contract lives in the agent directory

The prompt, the Pydantic schema, and the self-contained tools are the definition
of how ClassSync classifies an email. Both the deployed runtime and the local
backend need them. There were two options:

1. Keep a copy in `backend/` and a copy in `app/ClassSyncAgent/`.
2. Keep one copy inside the CodeZip boundary and have the backend import it.

Option 1 fails quietly and expensively. Two prompts drift, and once they drift
local testing stops predicting production behaviour — you tune a threshold
locally and the deployed agent never sees the change. There is no compiler error
for "these two prompts used to be identical".

So the single copy lives at `app/ClassSyncAgent/classsync/`, and
`backend/__init__.py` is a path shim:

```python
_AGENT_DIR = Path(__file__).resolve().parent.parent / "app" / "ClassSyncAgent"
if _AGENT_DIR.is_dir():
    sys.path.insert(0, str(_AGENT_DIR))
```

Because `backend/__init__.py` runs before any `backend.*` submodule, every
backend module can `from classsync.schemas import Classification`.
`backend/models/schemas.py` re-exports the contract names so the many modules
that already import from `backend.models.schemas` keep working, and
`backend/agent/prompts.py` is a one-line re-export of the shared prompt. A change
to the classification contract therefore cannot apply to only one of the two
execution paths.

**Rules that follow:**

- Nothing under `app/ClassSyncAgent/` may import from `backend`.
- Anything the deployed agent needs goes under `app/ClassSyncAgent/`, not beside
  it.
- Tools requiring the student's Google grant (`check_calendar_conflicts`) or
  local history (`recall_user_preferences`) live in `backend/agent/tools.py` and
  are appended to `CORE_TOOLS` at runtime. They are absent from the cloud bundle
  by design, not by oversight — see `.kiro/specs/classsync/design.md`, decision 2.
- `app/ClassSyncAgent/pyproject.toml` is the deployed dependency list.
  `backend/requirements.txt` is the local one. Adding a dependency the agent
  imports means editing the former.

## Identity rule

Two ids exist and are never interchangeable:

- `Event.id` — internal ClassSync UUID. Used by every UI-facing endpoint
  (`/api/events/{event_id}/approve`).
- `Event.calendar_event_id` — Google Calendar's id, `None` until written. Used by
  every Google-facing endpoint (`DELETE /api/calendar/{calendar_event_id}`).

Conflating them is what previously made stored events unreconcilable with the
calendar.
