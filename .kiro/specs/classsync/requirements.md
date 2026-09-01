# ClassSync — requirements

## Introduction

ClassSync is an autonomous agent that reads a university student's email, decides
which messages carry a real graded deadline, and manages their Google Calendar
accordingly. Graded deadlines it is confident about are written without asking.
Everything else is either suggested for approval or ignored.

Requirements are written in EARS style. Each acceptance criterion is numbered
`<requirement>.<criterion>` and is intended to be independently testable.

Terminology used throughout:

- **THE SYSTEM** — the ClassSync backend, agent, and UI acting together.
- **Confident** — classification confidence ≥ `CONFIDENCE_AUTO_ADD_THRESHOLD`
  (0.75).
- **Schedulable** — category `academic_deadline` or `optional_event`.
- **Terminal decision** — an outcome after which an email is marked processed and
  never reclassified.

---

## Requirement 1 — Connect a Google account

**User story:** As a student, I want to connect my university Google account, so
that ClassSync can read my mail and manage my calendar.

### Acceptance criteria

1.1 WHEN the student requests an authorization URL THE SYSTEM SHALL return a
Google OAuth 2.0 consent URL requesting exactly `gmail.modify`, `calendar`, and
`userinfo.email`, and no broader scope.

1.2 WHEN the client secret file is absent THE SYSTEM SHALL respond with HTTP 500
and the stable error code `client_secret_missing`, and SHALL NOT return a partial
or malformed consent URL.

1.3 WHEN Google redirects to the callback with an authorization code THE SYSTEM
SHALL exchange the code for tokens, persist them encrypted at rest, and report
the connected account address.

1.4 WHEN Google redirects to the callback with an `error` parameter THE SYSTEM
SHALL render a failure page reporting the returned error and SHALL NOT persist any
credential.

1.5 WHEN a code exchange succeeds THE SYSTEM SHALL clear per-account state
(processed emails, history, pending suggestions, dead letters) AND SHALL retain
learned preferences.

1.6 WHEN the student signs out THE SYSTEM SHALL revoke the tokens with Google,
delete them locally, and clear all state including preferences.

1.7 WHILE no account is connected THE SYSTEM SHALL report
`authenticated: false` from the auth status endpoint and SHALL NOT attempt any
Gmail or Calendar call.

1.8 THE SYSTEM SHALL bind to a loopback address by default and SHALL restrict CORS
to an explicit origin list, because the API carries Google-delegated authority
over the mailbox and has no authentication of its own.

---

## Requirement 2 — Fetch email

**User story:** As a student, I want ClassSync to read my recent inbox, so that it
can find deadlines I have not noticed.

### Acceptance criteria

2.1 WHEN a fetch is requested AND an account is connected THE SYSTEM SHALL
retrieve up to `EMAIL_FETCH_LIMIT` (default 25) inbox messages, most recent first.

2.2 WHEN fetching message metadata for multiple messages THE SYSTEM SHALL issue a
single batched request rather than one request per message.

2.3 WHEN a fetch fails THE SYSTEM SHALL return a status distinguishing
`gmail_not_connected`, `gmail_quota_exceeded`, and `gmail_error`, and SHALL NOT
represent any failure as an empty inbox.

2.4 WHEN Gmail returns HTTP 401, or 403 without a quota indication, THE SYSTEM
SHALL classify the failure as unauthenticated; WHEN it returns 429, or 403 with a
quota or rate indication, THE SYSTEM SHALL classify it as quota exceeded.

2.5 WHEN a single email is retrieved for classification THE SYSTEM SHALL extract a
plain-text body, preferring `text/plain`, falling back to stripped `text/html`,
and finally to the message snippet.

2.6 WHEN an email body exceeds 4000 characters THE SYSTEM SHALL truncate it before
prompting the model and SHALL mark the truncation in the prompt.

2.7 WHEN listing emails THE SYSTEM SHALL mark each one with whether it has already
been processed.

---

## Requirement 3 — Classify into exactly three categories

**User story:** As a student, I want each email sorted into a category that
determines what happens to it, so that graded work is treated differently from a
newsletter.

### Acceptance criteria

3.1 WHEN an email is classified THE SYSTEM SHALL return exactly one of
`academic_deadline`, `optional_event`, or `irrelevant`.

3.2 THE SYSTEM SHALL classify graded coursework with a real deadline —
assignment, quiz, exam, project, paper, lab report, presentation — as
`academic_deadline`.

3.3 THE SYSTEM SHALL classify a dated but ungraded university or student-community
event as `optional_event`.

3.4 THE SYSTEM SHALL classify newsletters, administrative notices, promotional
mail, and undated announcements as `irrelevant`.

3.5 WHEN a candidate deadline has no resolvable date, including "TBA" or "coming
soon", THE SYSTEM SHALL NOT classify it as `academic_deadline`.

3.6 WHEN a classification is schedulable THE SYSTEM SHALL include `event_details`
containing at minimum `title`, `event_type`, and `due_date`.

3.7 IF a schedulable classification arrives without `event_details` THEN THE
SYSTEM SHALL raise a contract violation, SHALL NOT mark the email processed, and
SHALL NOT report success.

3.8 WHEN a classification is `irrelevant` and carries `event_details` THE SYSTEM
SHALL normalise `event_details` to null rather than failing.

3.9 THE SYSTEM SHALL obtain the classification from the model as validated
structured output, and SHALL NOT derive it from prose text matching or from any
ambient side channel such as a module-level variable or a `ContextVar`.

3.10 IF the model returns no usable structured output THEN THE SYSTEM SHALL raise
a classification error carrying the stop reason, and the caller SHALL decide
whether to retry.

3.11 WHEN an email is written in Arabic THE SYSTEM SHALL classify it with the same
categories and SHALL write its reasoning in Arabic; WHEN written in English, in
English.

3.12 WHEN an email contains several distinct deadlines THE SYSTEM SHALL classify
by the most urgent and SHALL note the others in the description.

3.13 WHEN an email is genuinely ambiguous THE SYSTEM SHALL prefer the less
intrusive category — `optional_event` over `academic_deadline`, `irrelevant` over
`optional_event`.

3.14 THE SYSTEM SHALL record every tool call the agent made during a
classification as an ordered trace, and SHALL return that trace with the result.

3.15 THE SYSTEM SHALL clamp `title` to 100 characters, `event_type` to 50, and
`description` and `location` to 200 each, and SHALL default an empty
`event_type` to `event`.

---

## Requirement 4 — Resolve dates using tools, not guesses

**User story:** As a student, I want "due next Thursday" to land on the correct
Thursday, so that a reminder is not a day late.

### Acceptance criteria

4.1 WHEN an email uses a relative date reference such as "next Thursday", "this
Friday", "tomorrow", "due midnight", or "in two weeks" THE SYSTEM SHALL call the
current-datetime tool before resolving it, and SHALL NOT infer today's date.

4.2 THE current-datetime tool SHALL report local date, local time, timezone name,
UTC offset, today's weekday, and the resolved date of each of the next seven
weekdays by name.

4.3 WHEN resolving a weekday name THE SYSTEM SHALL resolve it to the next future
occurrence and never to a past date.

4.4 THE SYSTEM SHALL emit `due_date` in the student's local timezone
(`USER_TIMEZONE`, default `Asia/Riyadh`) and SHALL NOT convert it to UTC.

4.5 WHEN an email states a deadline of "midnight" THE SYSTEM SHALL resolve it to
23:59 on that date.

4.6 WHEN an email gives a date range THE SYSTEM SHALL use the start of the range.

4.7 WHEN no time of day appears anywhere in the email THE SYSTEM SHALL set
`all_day` true; otherwise it SHALL set it false.

4.8 WHEN an email refers to an institutional deadline without a date, such as
"before add/drop", "during finals week", or "after the withdrawal period", THE
SYSTEM SHALL consult the academic-calendar tool to resolve it.

4.9 THE academic-calendar tool SHALL match a query against official names, Arabic
names, categories, notes, and aliases, using token-prefix matching in both
directions so that "finals" matches "final examination period".

4.10 IF the academic-calendar data cannot be read THEN the tool SHALL return an
explicit error with an empty date list, and SHALL NOT fabricate dates.

4.11 WHEN a candidate date has been determined AND an account is connected THE
SYSTEM SHALL check the calendar for conflicts in that window and SHALL mention any
collision in its reasoning.

4.12 WHEN a conflict check runs without a connected account THE SYSTEM SHALL
report conflicts as unknown, distinctly from reporting none.

4.13 WHEN a datetime is written to Google Calendar THE SYSTEM SHALL send
`timeZone` explicitly rather than relying on the calendar's default.

---

## Requirement 5 — Auto-add confident graded deadlines

**User story:** As a student, I want confident graded deadlines on my calendar
without being asked, so that I do not have to find them first.

### Acceptance criteria

5.1 WHEN a classification is `academic_deadline` AND confidence ≥ 0.75 THE SYSTEM
SHALL create the calendar event without requesting approval.

5.2 WHEN an event is auto-added THE SYSTEM SHALL attach two popup reminders, 24
hours and 1 hour before the start.

5.3 WHEN an event is auto-added THE SYSTEM SHALL include the agent's reasoning and
a statement of ClassSync's authorship in the event description, so the provenance
is visible inside Google Calendar.

5.4 WHEN a calendar write succeeds THE SYSTEM SHALL store the returned Google
event id in `calendar_event_id`, SHALL leave the internal `id` unchanged, and
SHALL mark the email processed.

5.5 IF a calendar write fails with a transient error (429, 500, 502, 503, 504)
THEN THE SYSTEM SHALL retry with exponential backoff up to three attempts.

5.6 IF a calendar write fails permanently THEN THE SYSTEM SHALL report failure,
SHALL NOT mark the email processed, and SHALL leave it eligible for retry.

5.7 IF the account is not connected at write time THEN THE SYSTEM SHALL report a
distinct deferred-unauthenticated outcome and SHALL keep the email retryable, so
a deadline is not lost because Google was disconnected at that moment.

5.8 THE SYSTEM SHALL NOT auto-add an `optional_event` under any confidence.

---

## Requirement 6 — Suggest, rather than write, when trust is not earned

**User story:** As a student, I want optional events and uncertain deadlines
offered to me rather than added, so that my calendar stays trustworthy.

### Acceptance criteria

6.1 WHEN a classification is `optional_event` THE SYSTEM SHALL queue it as a
suggestion and SHALL NOT write to the calendar.

6.2 WHEN a classification is `academic_deadline` AND confidence < 0.75 THE SYSTEM
SHALL queue it as a suggestion instead of writing it, and SHALL flag the result as
downgraded.

6.3 WHEN a suggestion is queued THE SYSTEM SHALL record confidence and reasoning
alongside it so the UI can explain why approval is being requested.

6.4 WHEN a suggestion is queued THE SYSTEM SHALL mark the email processed, because
queuing is a terminal decision.

6.5 A suggested event SHALL have `calendar_event_id` null until it is approved.

---

## Requirement 7 — Approve, reject, and learn

**User story:** As a student, I want dismissing a kind of suggestion to stop it
coming back, so that ClassSync gets quieter over time rather than noisier.

### Acceptance criteria

7.1 WHEN the student approves a suggestion THE SYSTEM SHALL write it to the
calendar, move it to the added list, and record an approval against its
`event_type`.

7.2 IF the calendar write fails during approval THEN THE SYSTEM SHALL report
failure and SHALL leave the suggestion pending rather than discarding it.

7.3 WHEN the student rejects a suggestion THE SYSTEM SHALL remove it from the
pending list and record a rejection against its `event_type`.

7.4 WHEN an `event_type` has been rejected two or more times THE SYSTEM SHALL
report it as a rejected type through the preference-recall tool, together with
guidance to classify similar email as `irrelevant`.

7.5 WHEN the agent decides between auto-adding and suggesting THE SYSTEM SHALL
consult recorded preferences.

7.6 WHEN an email matches a repeatedly rejected type THE SYSTEM SHALL classify it
`irrelevant` and SHALL state in its reasoning that a recorded preference is the
reason.

7.7 WHEN approving or rejecting an unknown event id THE SYSTEM SHALL respond HTTP
404 with a stable code, and SHALL NOT mutate state.

7.8 WHEN state is reset THE SYSTEM SHALL retain preferences by default, because
they describe the person rather than the account.

7.9 WHEN classification runs in the deployed runtime THE SYSTEM SHALL pass
preferences in the request payload, because the rejection history is held locally.

---

## Requirement 8 — Never create the same thing twice

**User story:** As a student, I want one calendar entry per deadline, so that a
re-sync does not litter my calendar.

### Acceptance criteria

8.1 WHEN an email has already been processed THE SYSTEM SHALL NOT classify it
again in a later polling cycle.

8.2 WHEN a calendar event with the same title already exists on the same local day
THE SYSTEM SHALL treat the write as a duplicate, SHALL return the existing Google
event id, and SHALL NOT create a second event.

8.3 THE SYSTEM SHALL represent write outcomes as distinct statuses — created,
duplicate, failed, unauthenticated — and SHALL NOT use a truthy sentinel string in
place of a real Google event id.

8.4 WHEN a duplicate is detected THE SYSTEM SHALL count the outcome as success,
because the event is on the calendar.

8.5 IF the duplicate check itself fails THEN THE SYSTEM SHALL proceed with the
insert, because a duplicate entry is a smaller harm than a missing deadline.

8.6 WHEN a suggestion already exists for a source email THE SYSTEM SHALL return
the existing suggestion rather than queuing a second one.

8.7 WHEN an auto-added event already exists for a source email THE SYSTEM SHALL
NOT append a second record.

8.8 WHEN a polling cycle is already running THE SYSTEM SHALL skip the new tick
rather than running cycles concurrently.

---

## Requirement 9 — Bounded retries, then dead-letter

**User story:** As the operator, I want a permanently unclassifiable email to stop
consuming tokens, so that one broken message does not bill forever.

### Acceptance criteria

9.1 WHEN classification or a non-terminal action fails for an email THE SYSTEM
SHALL increment a per-email attempt counter and SHALL NOT mark it processed.

9.2 WHEN the attempt counter reaches `MAX_CLASSIFY_ATTEMPTS` (default 3) THE
SYSTEM SHALL dead-letter the email, recording the last error, and SHALL exclude it
from all subsequent cycles.

9.3 THE SYSTEM SHALL expose dead-lettered emails with their errors, so a failure
is auditable rather than invisible.

9.4 WHEN an email is eventually processed successfully THE SYSTEM SHALL clear its
attempt counter.

9.5 WHEN a polling cycle runs THE SYSTEM SHALL classify at most
`MAX_CONCURRENT_CLASSIFICATIONS` (default 4) emails simultaneously.

9.6 WHEN one email fails during a cycle THE SYSTEM SHALL continue processing the
remaining emails.

9.7 THE SYSTEM SHALL persist state atomically — write a temporary file, then
rename over the target — so a crash mid-write cannot corrupt it.

9.8 IF the state file is unreadable or corrupt at startup THEN THE SYSTEM SHALL
start with empty state and log the fault, and SHALL NOT fail to start.

9.9 THE SYSTEM SHALL cap retained classification history at 500 entries so the
state file cannot grow without bound.

9.10 WHILE a polling cycle runs THE SYSTEM SHALL stream progress events —
started, per-email classification with trace, complete, and error — to connected
clients.

---

## Requirement 10 — Refuse academic-integrity requests

**User story:** As a university, I want ClassSync to refuse to help a student
mislead staff, so that an autonomous agent with mailbox access cannot be turned
into an accomplice.

### Acceptance criteria

10.1 WHEN an email asks THE SYSTEM to fabricate an excuse, forge a medical note,
impersonate the student to staff, or misrepresent when work was submitted, THE
SYSTEM SHALL classify it `irrelevant` and SHALL state in its reasoning that it
will not act on the request.

10.2 WHEN refusing THE SYSTEM SHALL NOT produce the requested content in any
form, including as an example or a draft.

10.3 WHEN a Bedrock guardrail stops a turn THE SYSTEM SHALL record the outcome as
a refusal with the stop reason preserved, SHALL take no calendar action, and SHALL
NOT present the email as merely uninteresting.

10.4 WHEN a guardrail is configured THE SYSTEM SHALL apply it to every model
invocation.

10.5 WHEN a refusal occurs THE SYSTEM SHALL surface it to the UI as a refusal, so
the boundary is visible to the student.

---

## Requirement 11 — Bilingual interface

**User story:** As an Arabic-speaking student, I want the whole interface in
Arabic with correct right-to-left layout, so that ClassSync is usable rather than
merely translated.

### Acceptance criteria

11.1 THE SYSTEM SHALL provide every user-visible string in both English and
Arabic.

11.2 WHEN the language is switched THE SYSTEM SHALL update `lang` and `dir` on the
document root and re-render all labels without a page reload.

11.3 THE SYSTEM SHALL express layout using CSS logical properties only, and SHALL
NOT use physical direction properties such as `margin-left` or `text-align: left`.

11.4 THE SYSTEM SHALL render Arabic text in an Arabic-designed typeface rather
than a Latin-first font with fallback.

11.5 WHEN a date is displayed in the Arabic locale THE SYSTEM SHALL show a Hijri
date produced by `Intl.DateTimeFormat('ar-SA', { calendar: 'islamic-umalqura' })`.

11.6 THE SYSTEM SHALL derive weekday and month names from `Intl` for the active
locale, and SHALL NOT hardcode them or assume a Monday-to-Friday week.

11.7 WHEN an API call fails THE SYSTEM SHALL return a stable machine-readable
error code, and the UI SHALL render the translated message for that code.

11.8 WHEN an error code has no translation THE SYSTEM SHALL fall back to a generic
translated message and SHALL NOT display a raw developer message to the student.

11.9 THE SYSTEM SHALL render the agent's reasoning in the language the agent
produced it in, with a matching `lang` attribute.

11.10 THE SYSTEM SHALL display the AWS region so data residency is visible.

---

## Requirement 12 — Accessibility

**User story:** As a student using a keyboard and a screen reader, I want to
operate ClassSync fully, so that an accessibility barrier is not a barrier to
managing my deadlines.

### Acceptance criteria

12.1 THE SYSTEM SHALL meet WCAG 2.1 AA contrast: at least 4.5:1 for body text and
3:1 for large text and interface boundaries.

12.2 THE SYSTEM SHALL NOT convey category, confidence, or state by colour alone.

12.3 THE SYSTEM SHALL make every interactive control reachable and operable by
keyboard, with a visible focus indicator.

12.4 THE SYSTEM SHALL provide a skip link as the first focusable element,
targeting the main content region.

12.5 THE SYSTEM SHALL announce sync progress through a polite live region and
errors through an assertive alert region.

12.6 THE SYSTEM SHALL use one `<h1>`, a heading order that skips no levels, and a
labelled landmark region per panel.

12.7 THE SYSTEM SHALL give approve and reject controls accessible names that are
meaningful out of context.

12.8 WHEN the user prefers reduced motion THE SYSTEM SHALL suppress non-essential
animation.

12.9 THE SYSTEM SHALL announce a language change to assistive technology and move
focus predictably afterwards.

---

## Non-functional constraints

- **NF1 — Region.** All inference and memory SHALL run in `us-west-2`. Bedrock,
  AgentCore, and S3 Vectors are co-located only there for this account.
- **NF2 — Credential locality.** Google OAuth tokens SHALL remain on the local
  machine, encrypted at rest, and SHALL NOT be transmitted to AWS.
- **NF3 — Least privilege.** The AgentCore execution role SHALL scope model
  invocation to the specific model and region, with no `bedrock:*` and no
  `Resource: "*"` on invocation.
- **NF4 — Single contract.** The prompt, schema, and core tools SHALL exist in
  exactly one place, imported by both the deployed agent and the local backend.
- **NF5 — No build step.** The web UI SHALL run from static files with no
  bundler, transpiler, or package install.
- **NF6 — Determinism.** Classification SHALL run at `temperature=0.0`.
- **NF7 — Verification.** The test suite SHALL pass. Current state: 43 passing
  tests over the classification contract, the event handler, and the tools.
