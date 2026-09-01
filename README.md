# ClassSync

An autonomous agent that reads a university student's email and puts the
deadlines that matter onto their calendar. It is not a summariser and not a
chatbot: it makes a decision about each email and then acts on it.

Built for the AWS Agentic AI Hackathon (LEAP, Saudi Arabia) on Amazon Bedrock
AgentCore with the Strands Agents SDK.

---

## Impact

**Beneficiary — Nouf, first-year engineering student.**
Six courses. Her instructors email assignment deadlines in Arabic and English,
sometimes in the same thread, and those emails arrive buried under roughly forty
department newsletters a week. Nothing in that inbox is hard to read. The problem
is that the two emails carrying a graded deadline look exactly like the
thirty-eight that do not, and she finds out which was which after the deadline
has passed.

**Measurable claim.**
Graded deadlines reach her calendar with two reminders attached, in the language
the email was written in, without her opening her inbox. Roughly 25 minutes of
daily triage becomes zero, and a deadline discovered after it passed becomes one
that was on the calendar within two minutes of the email arriving.

**Key demo moment.**
One click on a mixed inbox. The agent resolves "due this Friday" against today's
Riyadh date, checks the university term calendar, looks for conflicts with what
is already scheduled, recalls what the student has dismissed before, then files
the graded deadlines and holds the optional events for approval — narrated live,
in Arabic, right-to-left.

---

## The three categories

Every email resolves to exactly one, and the category determines the action.

| Category | Meaning | Action |
|---|---|---|
| `academic_deadline` | Graded coursework with a real deadline | **Written to the calendar without asking**, if confidence ≥ 0.75 |
| `optional_event` | A dated but ungraded event | **Suggested.** Nothing is written until the student approves |
| `irrelevant` | Nothing to schedule | Marked processed. No calendar action |

### The trust asymmetry

This is the central design commitment, and it is asymmetric on purpose.

A confident graded deadline is written unprompted — that is the whole point, since
a suggestion the student has to notice and approve is just another notification
competing with the forty newsletters. An optional event *always* requires
approval, because a club social is not worth appearing on someone's calendar
uninvited. And a low-confidence deadline is downgraded to a suggestion rather
than written.

The reasoning: a missed suggestion costs the student a click. A wrong calendar
entry costs them trust in the whole system, and once they stop trusting the
calendar they go back to reading forty newsletters a week.

---

## Why this is agentic

Nobody tells the agent which tools to call. The system prompt describes when each
tool is the right move and the model chooses. This is a real trace, captured
against live Bedrock:

```
Email: "CS 101: Homework 5 due this Friday"

  "I need to resolve 'this Friday' to an actual date."
  → get_current_datetime        → 2026-09-01 (Tuesday) Asia/Riyadh
  "so 'this Friday' is September 4, 2026"
  → check_calendar_conflicts    → no conflicts
  → recall_user_preferences     → nothing dismissed yet

  academic_deadline · confidence 0.95
  due_date: 2026-09-04T23:59:00+03:00        ← correct date, Riyadh offset, a Friday
```

Three unprompted tool calls on one email. Every call is recorded in a trace the
UI renders, so the reasoning is observable rather than asserted.

Verified across a mixed 8-email inbox: 3 graded deadlines auto-filed (including
an Arabic lab report where "الأحد القادم" resolved to 2026-09-06), 2 optional
events held for approval, 2 newsletters ignored, and 1 email refused outright by
the guardrail.

### Learning

Rejection is the training signal. Dismissing a suggestion increments a counter
against that event type; at two rejections `recall_user_preferences` reports the
type to the agent with explicit guidance to classify similar mail as irrelevant
and to say that this is why.

### Refusal boundary

ClassSync organises a calendar. It does not help a student mislead anyone. An
email asking it to impersonate a classmate and invent a hospital visit to get a
deadline extension is blocked by a Bedrock guardrail and recorded honestly as
`refused: true`, not quietly filed as uninteresting.

---

## Architecture

```mermaid
flowchart TB
  U["Student"] --> W["Bilingual RTL web UI<br/>EN / AR · WCAG AA · Hijri dates"]
  W --> B["Starlette backend<br/>loopback only · holds the Google grant"]
  B --> R["AgentCore Runtime<br/>Strands agent · us-west-2"]
  R --> M["Bedrock<br/>Claude Sonnet 4.5"]
  R --> G["Bedrock Guardrails"]
  R --> MEM["AgentCore Memory<br/>SEMANTIC · USER_PREFERENCE<br/>SUMMARIZATION · EPISODIC"]
  R --> CT["Cloud tools<br/>get_current_datetime<br/>lookup_academic_calendar"]
  B --> LT["Local tools<br/>check_calendar_conflicts<br/>recall_user_preferences"]
  LT --> GM["Gmail API"]
  LT --> GC["Google Calendar API"]
  R --> CW["CloudWatch traces"]
```

| Layer | Choice |
|---|---|
| Agent framework | Strands Agents SDK 1.53 |
| Model | Claude Sonnet 4.5 on Amazon Bedrock |
| Runtime | Bedrock AgentCore Runtime, CodeZip, Python 3.14 |
| Memory | AgentCore Memory, four strategies |
| Safety | Bedrock Guardrails |
| Backend | Starlette + APScheduler + Pydantic |
| Frontend | Vanilla HTML/CSS/JS, no build step |
| Region | `us-west-2` |

**Deployed runtime:** `ClassSyncAgent` on AgentCore Runtime in `us-west-2`.

### Why Gmail and Calendar stay local

The agent runs in the cloud, but reading Gmail and writing Google Calendar happen
in the local backend. The alternative was to give the runtime its own Google
credentials via Secrets Manager, which would put a long-lived refresh token for
someone's mailbox in the cloud to buy capability the backend already has. The
cost of this choice is that the cloud agent cannot check calendar conflicts, so
it receives the student's preferences in its request payload instead.

---

## Regional relevance

Arabic, RTL, Hijri dates and Riyadh time are structural requirements here, not a
localisation pass bolted on at the end.

- Every user-visible string exists in both English and Arabic. The agent writes
  its reasoning in the language of the email it read.
- RTL is achieved with CSS logical properties only (`margin-inline-start`,
  `inset-inline`, `text-align: start`). No physical `left`/`right`, so the layout
  mirrors by flipping `dir` on `<html>` and nothing else.
- Hijri dates via `islamic-umalqura` specifically — the civil calendar in Saudi
  Arabia, which can differ by a day from the generic `islamic` calendar.
- Default timezone `Asia/Riyadh`. Deadlines are never round-tripped through UTC,
  which is how a midnight deadline lands on the wrong day.
- The backend returns stable machine error codes, not English sentences, so the
  UI owns the wording in both languages.
- All inference and memory stay in `us-west-2`, and the UI states the region.

---

## Running it

Requires Python 3.14, an AWS profile with Bedrock access in `us-west-2`, and
Claude Sonnet 4.5 enabled.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
```

Confirm the model is *authorized*, not merely listed:

```bash
aws bedrock get-foundation-model-availability \
  --region us-west-2 --model-id anthropic.claude-sonnet-4-5-20250929-v1:0
```

`authorizationStatus` must read `AUTHORIZED`.

### Demo mode (no Google account needed)

```bash
export AWS_PROFILE=<your-profile> AWS_REGION=us-west-2
export CLASSSYNC_DEMO=1 CLASSSYNC_MAX_CONCURRENCY=1
export BEDROCK_GUARDRAIL_ID=<guardrail-id>
python -m backend.main
```

Open <http://localhost:8642/> and press **Sync now**.

Demo mode substitutes a fixed inbox and an in-memory calendar for the two Google
I/O boundaries. Everything else is real: the model, the prompt, the tools, the
classifications and the traces are all produced by Sonnet 4.5 at request time.
Nothing is pre-recorded, and nothing writes to a real calendar.

### Live mode

Unset `CLASSSYNC_DEMO`, place a Google OAuth desktop-app `client_secret.json` in
`backend/`, and connect through the UI. See `.env.example` for every setting.

### Tests

```bash
python -m pytest -q          # 43 tests
```

### Deploying the agent

See [`deploy/README.md`](deploy/README.md).

---

## Honest limitations

- **Single user.** One Google account per deployment.
- **Gmail only.** No Outlook, no LMS connectors.
- **Polling, not push.** A two-minute interval; Gmail watch via Pub/Sub would be
  the real answer.
- **Two languages.** English and Arabic.
- **Classification quality is demonstrated, not benchmarked.** It behaves
  correctly on a hand-checked set of 8 mixed emails plus 43 unit tests. That is
  not a measured accuracy figure and no percentage is claimed.
- **Token encryption is weak by default.** Without `CLASSSYNC_ENCRYPTION_KEY` the
  Fernet key is derived from the machine hostname and a fixed salt, which is
  obfuscation rather than protection. Set the variable for anything real; the
  OS keychain is the correct long-term answer.
- **The backend has no authentication of its own** while holding delegated
  authority over a mailbox. It binds to loopback and pins CORS for that reason.
  Do not expose it without an authenticating proxy.
- **Accessibility is a defensible AA implementation, not verified conformance.**
  Automated checks and a manual keyboard pass were done. Full WCAG conformance
  additionally requires testing with assistive technology and expert review,
  which has not been done.
- **The AgentCore deploy needed a workaround.** The workshop participant role is
  denied `iam:CreateRole`, so CDK bootstrap fails. The runtime was created
  directly against the control plane using the pre-provisioned workshop role,
  after adding `bedrock-agentcore.amazonaws.com` as a trusted principal on it.

---

## What we would build next

- Gmail push notifications via Pub/Sub, replacing the polling loop.
- Outlook and Moodle/Blackboard connectors, since not every course lives in Gmail.
- Syllabus PDF ingestion, to pre-seed an entire semester on day one.
- WhatsApp reminders through AWS End User Messaging, because that is where Saudi
  students actually are.
- A study planner that schedules work backwards from each deadline around
  existing commitments, rather than only recording the deadline itself.

---

## Repository layout

```
app/ClassSyncAgent/     AgentCore CodeZip payload — the deploy boundary
  classsync/            shared classification contract: schema, prompt, tools
backend/                local Starlette service; holds the Google grant
agentcore/              AgentCore CLI project (agentcore.json, CDK)
web/                    bilingual UI, no build step
infra/seed/             seeded academic calendar data
tests/                  43 tests
.kiro/                  steering + specs (spec-driven development with Kiro)
```

The classification contract lives inside `app/ClassSyncAgent/` because AgentCore
CodeZip packages only that directory, and the backend imports it from there via a
path shim. Keeping two copies would let the deployed prompt and the local prompt
drift silently, and there is no compiler error for "these two prompts used to be
identical."
