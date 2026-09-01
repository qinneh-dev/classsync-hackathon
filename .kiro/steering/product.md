---
inclusion: always
---

# ClassSync — product

ClassSync is an autonomous agent that reads a university student's email and puts
the deadlines that matter onto their Google Calendar. It is not a summariser and
not a chatbot. It makes a decision about each email and then acts on it.

## Who it is for

**Nouf, first-year engineering student.** Six courses. Her instructors email
assignment deadlines in Arabic and English, sometimes in the same thread, and
those emails arrive buried under roughly forty department newsletters a week.
Nothing in that inbox is hard to read. The problem is that the two emails that
carry a graded deadline look exactly like the thirty-eight that do not, and she
finds out which was which after the deadline passes.

ClassSync exists so that a graded deadline reaches her calendar without her
having to find it first.

## The three categories

Every email resolves to exactly one of three categories
(`classsync/schemas.py::CategoryEnum`), and the category determines the action:

| Category | What it means | Action taken |
|---|---|---|
| `academic_deadline` | Graded coursework with a real deadline: assignment, quiz, exam, project, paper, lab report | **Written to the calendar without asking**, if confidence ≥ 0.75 |
| `optional_event` | A dated but ungraded university or student-community event: club meeting, guest speaker, career fair, workshop, hackathon | **Suggested.** Nothing is written until the student approves |
| `irrelevant` | Nothing to schedule: newsletters, admin notices, undated announcements, anything the student has repeatedly dismissed | Marked processed. No calendar action |

## The trust asymmetry

This is the product's central design commitment, and it is asymmetric on purpose.

1. **A confident graded deadline is written unprompted.** This is the only
   unprompted write in the system. It is also the whole point: a suggestion the
   student has to notice and approve is just another notification competing with
   the forty newsletters.
2. **An optional event always requires human approval.** A club social is not
   worth the intrusion of appearing on someone's calendar uninvited, no matter
   how confident the agent is.
3. **A low-confidence graded deadline is downgraded, not written.** Below
   `CONFIDENCE_AUTO_ADD_THRESHOLD` (0.75, `backend/config.py`) an
   `academic_deadline` becomes a suggestion. The event handler records this as
   `downgraded: true` so the UI can say why it is asking rather than acting.

The reasoning behind the asymmetry: a missed suggestion costs the student a
click. A wrong calendar entry costs them trust in the whole system, and once they
stop trusting the calendar they go back to reading forty newsletters a week.
When an email is genuinely ambiguous the agent is instructed to prefer the less
intrusive option — `optional_event` over `academic_deadline`, `irrelevant` over
`optional_event`.

## What the agent decides for itself

ClassSync is agentic in the operative sense: nobody tells it which tools to call.
The system prompt (`classsync/prompts.py`) describes when each tool is the right
move and the model chooses. On a single email it may call
`get_current_datetime` to resolve "due next Thursday",
`lookup_academic_calendar` to turn "before add/drop" into a date,
`check_calendar_conflicts` to find out the deadline lands during an exam she
already has, and `recall_user_preferences` to discover she has dismissed two
career fairs already and therefore should not be shown a third.

Every one of those calls is recorded in a trace that the UI renders. The agent's
reasoning is observable, not asserted.

## Learning

Rejection is the training signal. Dismissing a suggestion increments a counter
against that `event_type`; at two rejections the type is reported to the agent by
`recall_user_preferences` with explicit guidance to classify similar mail as
irrelevant and to say that this is why. Preferences survive a sign-out and a
state reset by default, because they describe the person and are slow to
re-earn.

## Refusal boundary

ClassSync organises a calendar. It does not help a student mislead anyone. If an
email asks it to fabricate an excuse, forge a medical note, impersonate the
student to staff, or misrepresent when work was submitted, it classifies the
email as `irrelevant` and states in its reasoning that it will not act on the
request. It does not draft the message anyway. When a Bedrock guardrail stops the
turn, that is recorded honestly as `refused: true` rather than being disguised as
an uninteresting email.

## Impact framing

The measurable outcome for Nouf is not "emails summarised". It is: graded
deadlines land on her calendar with two reminders attached, without her reading
her inbox, in the language the email was written in, with the agent's reasoning
visible so she can tell when to overrule it.
