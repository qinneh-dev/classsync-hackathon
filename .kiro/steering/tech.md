---
inclusion: always
---

# ClassSync — technology

## Stack

| Layer | Choice | Notes |
|---|---|---|
| Language | Python 3.14 | `runtimeVersion: PYTHON_3_14` in `agentcore/agentcore.json`; local venv is 3.14.7 |
| Agent framework | Strands Agents SDK 1.53 (`strands-agents==1.53.0`) | `Agent(...).invoke_async(prompt, structured_output_model=...)` |
| Model | Amazon Bedrock, Claude Sonnet 4.5 | Deployed runtime: `global.anthropic.claude-sonnet-4-5-20250929-v1:0` (`app/ClassSyncAgent/model/load.py`). Local backend defaults to the US profile `us.anthropic.claude-sonnet-4-5-20250929-v1:0`, overridable via `BEDROCK_MODEL_ID` |
| Runtime | Amazon Bedrock AgentCore Runtime, CodeZip build | `bedrock-agentcore==1.22.0`, `BedrockAgentCoreApp` serves `POST /invocations` and `GET /ping` on port 8080 |
| Memory | AgentCore Memory | Four strategies: SEMANTIC, USER_PREFERENCE, SUMMARIZATION, EPISODIC (`agentcore/agentcore.json`) |
| Deployment control plane | npm `@aws/agentcore` CLI + CDK | `agentcore/` project, `managedBy: "CDK"`, stack in `agentcore/cdk/lib/cdk-stack.ts` |
| Backend | Starlette 1.6 + APScheduler 3.11 + Pydantic 2.13 | `backend/main.py::create_app`, loopback bind, explicit CORS origins |
| Google I/O | `google-api-python-client`, Gmail v1 + Calendar v3 | Local only. Tokens encrypted at rest with Fernet |
| Frontend | Vanilla HTML/CSS/JS, no build step | Served as static files from `web/` by the backend |
| Tests | pytest, `asyncio_mode = auto` | 43 passing (`pytest.ini`, `tests/`) |

## Region: `us-west-2`, mandatory

`AWS_REGION` defaults to `us-west-2` and should not be changed. Bedrock with the
authorized Sonnet 4.5 profile, Bedrock AgentCore, and S3 Vectors are co-located
only there for this account. Moving the region does not degrade the system, it
breaks it — invocations fail with `ValidationException: Operation not allowed`.

Before deploying, confirm the model is *authorized*, not merely listed:

```bash
aws bedrock get-foundation-model-availability \
  --region us-west-2 --model-id anthropic.claude-sonnet-4-5-20250929-v1:0
```

`authorizationStatus` must read `AUTHORIZED`. Also check for stale environment
overrides, because `AWS_PROFILE` and `AWS_REGION` beat the config file:

```bash
env | grep -E '^AWS_(PROFILE|REGION|DEFAULT_REGION)='
```

## Deployment toolchain: the npm CLI, not the pip starter toolkit

Use the **npm `@aws/agentcore` CLI** with the `agentcore/` project directory
(`agentcore.json`, `aws-targets.json`, `cdk/`). Do **not** reintroduce the
deprecated pip `bedrock-agentcore-starter-toolkit` flow, which configures a
`.bedrock_agentcore.yaml` and owns the deploy itself. The two disagree about who
owns the resources: this project is `managedBy: "CDK"`, so a starter-toolkit
deploy would create a parallel, unmanaged runtime.

> `deploy/README.md` still documents the old `agentcore configure` /
> `agentcore deploy` starter-toolkit flow. It is stale and is tracked for rewrite
> in `.kiro/specs/classsync/tasks.md`. The `agentcore/` project is the source of
> truth.

## Hard rule: structured output, never a side channel

**Classification results arrive from Strands as `structured_output_model`, and by
no other route.** A tool must never publish its result into a module-level
variable, a `ContextVar`, or any other ambient location for the caller to pick up
afterwards.

This is not a style preference. It is the bug that made this application silently
produce zero calendar events. The earlier implementation had a tool write the
`Classification` into a `ContextVar` and had the caller read it back after
`invoke`. A `ContextVar` set inside a child context — which is where Strands runs
tool functions — **does not propagate back to the caller's context**. The caller
read `None` every time. The second code path was worse: it string-matched
category keywords out of the model's prose and always returned
`event_details=None`, so every classification was structurally incapable of
producing an event. Both paths reported success. No deadline ever reached the
calendar and nothing logged an error.

The correct shape, in `backend/agent/classifier.py` and
`app/ClassSyncAgent/main.py`:

```python
result = await agent.invoke_async(prompt, structured_output_model=Classification)
classification = getattr(result, "structured_output", None)
if classification is None:
    raise ClassificationError(...)          # never a silent success
classification = validate(classification, email_id)
```

Corollaries that follow from the same rule:

- **No silent successes.** If the model returns nothing usable, raise
  `ClassificationError`. The caller decides whether to retry; nothing downstream
  is permitted to treat the failure as success.
- **`ContextVar` and module globals are for observability only.** The tool-call
  trace in `classsync/tools.py` (`_trace`, `record`, `get_trace`) is a
  deliberate exception: it is diagnostic data rendered in the UI, and a lost
  trace entry costs a log line, not a deadline. It is never the decision itself.
- **A schedulable category with no `event_details` is a contract violation**, not
  a warning. `classsync/schemas.py::validate` raises `ContractViolation`, which
  the classifier translates into `ClassificationError`.
- **A guardrail stop is a legitimate outcome**, recorded as `refused: true` with
  `stop_reason` preserved — not a crash and not a bland `irrelevant`.

## Model choice

Sonnet 4.5 rather than Haiku, deliberately. The hard cases are relative-date
resolution near a month boundary, separating graded coursework from an optional
seminar, and reading mixed Arabic/English mail. Those reward the stronger model.
Roughly 3× the per-token cost, which at a few dozen emails a day is cents, and a
missed deadline costs the student far more. `temperature=0.0`: classification
wants consistency, not creativity.

## Concurrency, retries, and cost bounds

- `MAX_CONCURRENT_CLASSIFICATIONS = 4` — semaphore in `poller.py`, to avoid
  Bedrock throttling on a first run over a full inbox.
- `MAX_CLASSIFY_ATTEMPTS = 3` — then the email is dead-lettered. An
  unclassifiable email must not be re-sent to the model every two minutes
  forever; that is unbounded token spend on a permanently broken input.
- Email bodies are truncated to 4000 characters before prompting. Deadlines live
  near the top; unsubscribe footers do not.
- Gmail reads use one batched HTTP request; Google clients are cached and rebuilt
  only when the access token changes, because `build()` fetches a discovery
  document.
- Calendar writes retry with exponential backoff on 429/5xx only.

## Security posture

- The backend has no authentication of its own but holds Google-delegated
  authority over a mailbox and calendar. It therefore binds to `127.0.0.1` and
  CORS is an explicit origin list, never `*`. Do not bind `0.0.0.0` without an
  authenticating proxy in front.
- OAuth tokens are Fernet-encrypted on disk under the OS application-support
  directory.
- Google credentials never leave the machine. The AgentCore Runtime is the
  classification brain only; it receives email text and preferences, never a
  refresh token.
- The AgentCore execution role scopes `bedrock:InvokeModel` to one model in one
  region, including the underlying foundation-model ARNs the cross-region
  inference profile can route to. No `bedrock:*`, no `Resource: "*"`.
