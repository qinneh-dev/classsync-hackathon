---
inclusion: always
---

# ClassSync — regional and accessibility requirements

Arabic, RTL, Hijri dates, and Riyadh time are **structural requirements**. They
are not a localisation pass bolted on at the end. The beneficiary reads university
mail in both Arabic and English, often in the same thread, and a layout that only
works left-to-right is a broken layout for her, not a stylistic preference.

Treat these as acceptance criteria, not polish.

## Bilingual by construction

- Every user-visible string lives in `web/i18n.js` under both `en` and `ar`. No
  literal English text in `index.html` outside a `data-i18n` attribute, and no
  string built by concatenation in `app.js` — pluralisation and word order differ
  between the two languages, so counted strings are functions
  (`processedCount: (n) => ...`), not templates assembled at the call site.
- Switching language sets `<html lang>` and `<html dir>` from the active locale
  block (`dir: 'ltr' | 'rtl'`), and the switch is a single toggle button, not a
  `<select>`: two states, reachable in one keypress.
- The agent writes its `reasoning` in the language of the email it read. The UI
  must not translate or override it. Set `lang` on the element that renders it so
  a screen reader picks the right voice, and let `dir="auto"` handle a mixed-script
  sentence.
- Arabic text uses IBM Plex Sans Arabic; Latin uses Inter. Do not render Arabic in
  a Latin-first font with a fallback — the result is visibly wrong to a native
  reader.

## RTL: CSS logical properties only

Physical direction properties are forbidden in `web/styles.css`. RTL is achieved
by writing direction-agnostic CSS in the first place, not by a mirrored
stylesheet or a `[dir="rtl"]` override block, which doubles the surface area and
drifts.

| Do not use | Use |
|---|---|
| `margin-left` / `margin-right` | `margin-inline-start` / `margin-inline-end` |
| `padding-left` / `padding-right` | `padding-inline-start` / `padding-inline-end` |
| `left` / `right` | `inset-inline-start` / `inset-inline-end` |
| `text-align: left` | `text-align: start` |
| `border-left` | `border-inline-start` |
| `width` on a flow-relative box | `inline-size` |

Icons that encode direction (arrows, chevrons, progress) must flip. Icons that do
not (a clock, a checkmark, a logo) must not.

## Dates and time

- **Default timezone is `Asia/Riyadh`** (`USER_TIMEZONE` in `backend/config.py`,
  mirrored in `classsync/tools.py`). `get_current_datetime` reports local time and
  the prompt instructs the model to emit `due_date` in that same local zone. Do
  not convert to UTC anywhere in the classification path; a UTC round-trip is how
  a midnight deadline lands on the wrong day.
- Calendar writes send `timeZone: USER_TIMEZONE` explicitly rather than relying
  on the calendar's default.
- **Hijri dates alongside Gregorian**, formatted in the browser:

  ```js
  new Intl.DateTimeFormat('ar-SA', {
    calendar: 'islamic-umalqura',
    day: 'numeric', month: 'long', year: 'numeric',
  }).format(date);
  ```

  Umm al-Qura specifically — it is the civil calendar in Saudi Arabia, and the
  generic `islamic` calendar can differ by a day. Show Hijri in the Arabic locale;
  in English show Gregorian, with Hijri available as secondary text.
- Weekday names come from `Intl`, never a hardcoded array. The working week is not
  Monday-to-Friday here, so never assume a weekend position when rendering a
  week view.

## Error codes, not English sentences

The backend returns a **stable machine code** so the UI owns the wording in both
languages. `_error()` in `backend/api/routes.py` emits
`{"error": <code>, "detail": <developer message>}`; `GmailResult.message()`
returns codes like `gmail_not_connected` and `gmail_quota_exceeded`.

- `error` is a stable key. Renaming one is a breaking change: `web/i18n.js` must
  be updated in the same commit for both `en` and `ar`.
- `detail` is for logs and developers. **Never render `detail` to the student.**
- The UI looks up the code and falls back to `generic_error` when a code is
  unknown, so an unmapped code degrades to a translated sentence rather than an
  English stack trace.
- Codes currently in the contract include: `gmail_not_connected`,
  `gmail_quota_exceeded`, `gmail_error`, `calendar_not_connected`,
  `client_secret_missing`, `classification_failed`, `poll_failed`,
  `email_not_found`, `invalid_body`, `missing_fields`, `network_error`,
  `generic_error`.

## Accessibility: WCAG 2.1 AA

- Contrast ≥ 4.5:1 for body text and ≥ 3:1 for large text and UI boundaries.
  Confidence and category must never be signalled by colour alone — pair every
  colour with text or a shape.
- One `<h1>`, then a heading order that does not skip levels. Each panel is a
  `<section>` with `aria-labelledby` pointing at its own heading.
- Full keyboard operation, visible focus indicators, and a skip link as the first
  focusable element (`.skip-link` → `#main`).
- Live regions, already scaffolded in `index.html`: `#liveRegion` is
  `role="status" aria-live="polite"` for sync progress; `#banner` is
  `role="alert"` for errors; `#activityLog` announces additions only. Polite for
  progress so it never interrupts mid-sentence; assertive only for errors.
- Approve and Dismiss are real `<button>` elements with accessible names that make
  sense out of context — "Add to calendar" and "Dismiss", not "Yes" and "No".
- Respect `prefers-reduced-motion`: the activity pulse must stop animating.
- Announce a language switch, and move focus predictably afterwards.

Full WCAG conformance cannot be established by code review alone. Automated
checks plus this checklist get us to a defensible AA implementation; claiming
verified conformance would additionally require manual testing with assistive
technology and expert review, which has not been done. Say so rather than
overclaiming.

## Data residency

All inference and all AgentCore Memory stay in `us-west-2`
(`.kiro/steering/tech.md`). Email content and calendar data are processed in that
region and nowhere else, and the footer states the region to the student rather
than leaving it implicit. Google tokens never leave the local machine, so the
student's mailbox authority is not resident in AWS at all.
