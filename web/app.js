/**
 * ClassSync web UI.
 *
 * No framework and no build step. The most interesting part is the activity
 * panel: it renders the agent's tool-call trace as it arrives over SSE, so the
 * agent's multi-step reasoning is observable rather than merely asserted.
 *
 * Two rules this file follows throughout:
 *  - Never render a backend `detail` string to the student. The backend returns a
 *    stable `error` code; the wording lives in i18n.js for both languages.
 *  - Never use innerHTML with email or calendar data. Subjects are
 *    attacker-controlled text.
 */

'use strict';

const API = 'http://localhost:8642';
const LANG_KEY = 'classsync.lang';

/** Active language block from i18n.js. */
let L = I18N.en;
let lang = 'en';

/** Email ids already rendered into the activity log, to survive SSE reconnects. */
const seenActivity = new Set();

let eventSource = null;
let sseBackoff = 1000;

// ---------------------------------------------------------------------------
// Small DOM helpers
// ---------------------------------------------------------------------------

const $ = (id) => document.getElementById(id);

/** Build an element. Text goes through textContent, never innerHTML. */
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

/** Replace a panel's contents with a translated empty-state message. */
function showEmpty(node, key) {
  clear(node);
  node.appendChild(el('p', 'empty', L[key] || ''));
}

function announce(message) {
  // Reassigning textContent is what triggers the live region to speak.
  $('liveRegion').textContent = message;
}

// ---------------------------------------------------------------------------
// i18n
// ---------------------------------------------------------------------------

function applyLanguage(next) {
  lang = I18N[next] ? next : 'en';
  L = I18N[lang];

  const html = document.documentElement;
  html.lang = lang;
  html.dir = L.dir;

  document.querySelectorAll('[data-i18n]').forEach((node) => {
    const value = L[node.dataset.i18n];
    if (typeof value === 'string') node.textContent = value;
  });

  // The toggle advertises the language it switches *to*, not the current one.
  const other = lang === 'en' ? 'ar' : 'en';
  const btn = $('langBtn');
  btn.textContent = I18N[other].label;
  btn.lang = other;
  btn.setAttribute(
    'aria-label',
    other === 'ar' ? 'التبديل إلى العربية' : 'Switch to English'
  );

  try {
    localStorage.setItem(LANG_KEY, lang);
  } catch (_) {
    /* private browsing; the choice just will not persist */
  }

  announce(L.label);
  refreshAll();
}

// ---------------------------------------------------------------------------
// Dates
// ---------------------------------------------------------------------------

function fmtDateTime(iso, allDay) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';

  const opts = allDay
    ? { day: 'numeric', month: 'short', year: 'numeric' }
    : { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' };

  let text = new Intl.DateTimeFormat(L.locale, opts).format(date);

  // Umm al-Qura specifically: it is the civil calendar in Saudi Arabia, and the
  // generic `islamic` calendar can land a day off.
  if (lang === 'ar') {
    const hijri = new Intl.DateTimeFormat('ar-SA-u-ca-islamic-umalqura', {
      day: 'numeric',
      month: 'long',
      year: 'numeric',
    }).format(date);
    text += ` — ${hijri}`;
  }

  const relative = relativeLabel(date);
  return relative ? `${relative} · ${text}` : text;
}

function relativeLabel(date) {
  const startOfDay = (d) =>
    new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round(
    (startOfDay(date) - startOfDay(new Date())) / 86400000
  );
  if (days < 0) return L.overdue;
  if (days === 0) return L.today;
  if (days === 1) return L.tomorrow;
  return '';
}

// ---------------------------------------------------------------------------
// API
// ---------------------------------------------------------------------------

/**
 * Fetch JSON. Throws an Error whose `code` is a translatable i18n key, so no
 * caller ever has a reason to display a raw backend string.
 */
async function api(path, options) {
  let response;
  try {
    response = await fetch(API + path, options);
  } catch (_) {
    const err = new Error('network');
    err.code = 'network_error';
    throw err;
  }

  let body = null;
  try {
    body = await response.json();
  } catch (_) {
    /* empty or non-JSON body */
  }

  if (!response.ok) {
    const err = new Error(`HTTP ${response.status}`);
    err.code = (body && body.error) || 'generic_error';
    err.detail = body && body.detail; // logs only
    throw err;
  }
  return body;
}

function showError(err) {
  if (err && err.detail) console.warn('[classsync]', err.code, err.detail);
  const text = (err && L[err.code]) || L.generic_error;
  $('bannerText').textContent = text;
  $('banner').hidden = false;
}

function hideError() {
  $('banner').hidden = true;
}

// ---------------------------------------------------------------------------
// Auth
// ---------------------------------------------------------------------------

async function refreshAuth() {
  try {
    const data = await api('/api/auth/status');
    const account = $('account');
    if (data.authenticated) {
      account.hidden = false;
      account.textContent = data.email || '';
      $('connectBtn').textContent = L.disconnect;
      $('connectBtn').dataset.mode = 'disconnect';
    } else {
      account.hidden = true;
      $('connectBtn').textContent = L.connectGoogle;
      $('connectBtn').dataset.mode = 'connect';
    }
    return data.authenticated;
  } catch (err) {
    showError(err);
    return false;
  }
}

async function onConnectClick() {
  const btn = $('connectBtn');
  if (btn.dataset.mode === 'disconnect') {
    try {
      await api('/api/auth/logout', { method: 'POST' });
      await refreshAll();
    } catch (err) {
      showError(err);
    }
    return;
  }
  try {
    const { auth_url } = await api('/api/auth/url');
    // Google's consent screen refuses to render in an iframe, so a new tab it is.
    window.open(auth_url, '_blank', 'noopener');
  } catch (err) {
    showError(err);
  }
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

function badge(category) {
  const node = el('span', `badge badge-${category}`, L[category] || category);
  // Category is never signalled by colour alone; the label carries it too.
  return node;
}

function confidenceNode(value) {
  const pct = Math.round((Number(value) || 0) * 100);
  return el('span', 'meta', `${L.confidence}: ${pct}%`);
}

function eventCard(event, opts) {
  const card = el('article', 'card');

  const title = el('h4', 'card-title', event.title);
  title.dir = 'auto';
  card.appendChild(title);

  card.appendChild(
    el('p', 'card-when', fmtDateTime(event.start_time, event.all_day))
  );

  if (event.location) {
    const loc = el('p', 'meta', event.location);
    loc.dir = 'auto';
    card.appendChild(loc);
  }

  if (event.reasoning) {
    // The agent writes reasoning in the language of the email it read, so the UI
    // must not assume it matches the interface language.
    const why = el('p', 'card-why', event.reasoning);
    why.dir = 'auto';
    card.appendChild(why);
  }

  const meta = el('div', 'card-meta');
  meta.appendChild(el('span', 'meta', event.event_type));
  if (typeof event.confidence === 'number') {
    meta.appendChild(confidenceNode(event.confidence));
  }
  card.appendChild(meta);

  if (opts && opts.actions) {
    const actions = el('div', 'card-actions');

    const approve = el('button', 'btn btn-primary btn-sm', L.approve);
    approve.type = 'button';
    approve.addEventListener('click', () => decide(event.id, 'approve', approve));

    const reject = el('button', 'btn btn-ghost btn-sm', L.reject);
    reject.type = 'button';
    reject.addEventListener('click', () => decide(event.id, 'reject', reject));

    actions.append(approve, reject);
    card.appendChild(actions);
  }

  return card;
}

async function decide(eventId, action, button) {
  const buttons = button.parentElement.querySelectorAll('button');
  buttons.forEach((b) => (b.disabled = true));
  try {
    // Internal ClassSync id here, never the Google Calendar id.
    await api(`/api/events/${encodeURIComponent(eventId)}/${action}`, {
      method: 'POST',
    });
    announce(action === 'approve' ? L.approve : L.reject);
    await Promise.all([loadSuggested(), loadAuto(), loadCalendar()]);
  } catch (err) {
    showError(err);
    buttons.forEach((b) => (b.disabled = false));
  }
}

async function loadInbox() {
  const list = $('inboxList');
  try {
    const { emails } = await api('/api/emails?limit=25');
    $('inboxCount').textContent = emails.length;
    if (!emails.length) return showEmpty(list, 'inboxEmpty');

    clear(list);
    emails.forEach((email) => {
      const card = el('article', `card card-email${email.processed ? ' is-processed' : ''}`);
      const subject = el('h4', 'card-title', email.subject);
      subject.dir = 'auto';
      const from = el('p', 'meta', email.sender);
      from.dir = 'auto';
      card.append(subject, from, el('p', 'meta', fmtDateTime(email.received_date)));
      list.appendChild(card);
    });
  } catch (err) {
    $('inboxCount').textContent = '0';
    showEmpty(list, err.code === 'gmail_not_connected' ? 'inboxEmpty' : 'inboxEmpty');
    if (err.code !== 'gmail_not_connected') showError(err);
  }
}

async function loadAuto() {
  const list = $('autoList');
  try {
    const { events } = await api('/api/events/auto');
    $('autoCount').textContent = events.length;
    if (!events.length) return showEmpty(list, 'noAuto');
    clear(list);
    events.forEach((e) => list.appendChild(eventCard(e, { actions: false })));
  } catch (err) {
    showEmpty(list, 'noAuto');
  }
}

async function loadSuggested() {
  const list = $('suggestedList');
  try {
    const { events } = await api('/api/events/suggested');
    $('suggestedCount').textContent = events.length;
    if (!events.length) return showEmpty(list, 'noSuggested');
    clear(list);
    events.forEach((e) => list.appendChild(eventCard(e, { actions: true })));
  } catch (err) {
    showEmpty(list, 'noSuggested');
  }
}

/** All calendar events currently known, keyed by local YYYY-MM-DD. */
let calendarEvents = [];
/** First day of the month the grid is showing. */
let viewMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1);

function localKey(date) {
  // Build the key from local parts, not toISOString(), which shifts by the UTC
  // offset and would file a 23:59 Riyadh deadline under the following day.
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${m}-${d}`;
}

async function loadCalendar() {
  try {
    // Wide window so month navigation has data without a refetch per click.
    const { events } = await api('/api/calendar?days=180');
    calendarEvents = events;
    $('calendarCount').textContent = events.length;
  } catch (err) {
    calendarEvents = [];
    $('calendarCount').textContent = '0';
    if (err.code !== 'calendar_not_connected') showError(err);
  }
  renderCalendar();
}

function renderCalendar() {
  const root = $('calendarList');
  clear(root);

  if (!calendarEvents.length) {
    root.appendChild(el('p', 'empty', L.calendarEmpty));
    return;
  }

  const byDay = new Map();
  calendarEvents.forEach((event) => {
    const key = localKey(new Date(event.start_time));
    if (!byDay.has(key)) byDay.set(key, []);
    byDay.get(key).push(event);
  });

  root.appendChild(buildMonthToolbar());
  root.appendChild(buildMonthGrid(byDay));
}

function buildMonthToolbar() {
  const bar = el('div', 'cal-toolbar');

  const prev = el('button', 'cal-nav', '\u2039');
  prev.type = 'button';
  prev.setAttribute('aria-label', L.prevMonth);
  prev.addEventListener('click', () => {
    viewMonth = new Date(viewMonth.getFullYear(), viewMonth.getMonth() - 1, 1);
    renderCalendar();
  });

  const next = el('button', 'cal-nav', '\u203a');
  next.type = 'button';
  next.setAttribute('aria-label', L.nextMonth);
  next.addEventListener('click', () => {
    viewMonth = new Date(viewMonth.getFullYear(), viewMonth.getMonth() + 1, 1);
    renderCalendar();
  });

  const label = el(
    'h3',
    'cal-month',
    new Intl.DateTimeFormat(L.locale, { month: 'long', year: 'numeric' }).format(viewMonth)
  );
  label.id = 'calMonthLabel';

  // Chevrons point along the reading direction, so they must swap under RTL.
  if (L.dir === 'rtl') bar.append(next, label, prev);
  else bar.append(prev, label, next);
  return bar;
}

function buildMonthGrid(byDay) {
  const grid = el('div', 'cal-grid');
  grid.setAttribute('role', 'grid');
  grid.setAttribute('aria-labelledby', 'calMonthLabel');

  // Weekday names come from Intl, never a hardcoded array. The week starts
  // Sunday here; Monday-first would be wrong for this region.
  const head = el('div', 'cal-row cal-head');
  head.setAttribute('role', 'row');
  for (let i = 0; i < 7; i += 1) {
    const sample = new Date(2026, 1, 1 + i); // 2026-02-01 is a Sunday
    const cell = el(
      'div',
      'cal-weekday',
      new Intl.DateTimeFormat(L.locale, { weekday: 'short' }).format(sample)
    );
    cell.setAttribute('role', 'columnheader');
    head.appendChild(cell);
  }
  grid.appendChild(head);

  const first = new Date(viewMonth.getFullYear(), viewMonth.getMonth(), 1);
  const start = new Date(first);
  start.setDate(1 - first.getDay());
  const todayKey = localKey(new Date());

  let rendered = 0;
  for (let week = 0; week < 6; week += 1) {
    const row = el('div', 'cal-row');
    row.setAttribute('role', 'row');
    for (let day = 0; day < 7; day += 1) {
      const date = new Date(start);
      date.setDate(start.getDate() + week * 7 + day);
      const key = localKey(date);
      const events = byDay.get(key) || [];
      rendered += events.length;

      const cell = el('div', 'cal-day');
      cell.setAttribute('role', 'gridcell');
      if (date.getMonth() !== viewMonth.getMonth()) cell.classList.add('is-outside');
      if (key === todayKey) cell.classList.add('is-today');

      const num = el('span', 'cal-daynum', date.getDate());
      cell.appendChild(num);

      // Accessible name carries the full date plus the count, because the bare
      // number tells a screen-reader user nothing useful.
      const full = new Intl.DateTimeFormat(L.locale, {
        weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
      }).format(date);
      cell.setAttribute(
        'aria-label', events.length ? `${full} — ${events.length}` : full
      );

      events.slice(0, 3).forEach((event) => {
        const chip = el('button', `cal-chip cal-chip-${event.event_type || 'event'}`);
        chip.type = 'button';
        chip.dir = 'auto';
        if (!event.all_day) {
          chip.appendChild(
            el('span', 'cal-chip-time',
              new Intl.DateTimeFormat(L.locale, { hour: 'numeric', minute: '2-digit' })
                .format(new Date(event.start_time)))
          );
        }
        chip.appendChild(el('span', 'cal-chip-title', event.title));
        const detail = [event.title, event.location, event.reasoning]
          .filter(Boolean).join(' — ');
        chip.title = detail;
        chip.setAttribute('aria-label', detail);
        cell.appendChild(chip);
      });

      if (events.length > 3) {
        cell.appendChild(el('span', 'cal-more', L.moreEvents(events.length - 3)));
      }
      row.appendChild(cell);
    }
    grid.appendChild(row);
  }

  if (!rendered) {
    const note = el('p', 'empty', L.noEventsThisMonth);
    grid.appendChild(note);
  }
  return grid;
}

// ---------------------------------------------------------------------------
// Activity panel — the agent's reasoning, live
// ---------------------------------------------------------------------------

function activityCard(payload) {
  const card = el('article', 'card card-activity');

  if (payload.email_subject) {
    const subject = el('h4', 'card-title', payload.email_subject);
    subject.dir = 'auto';
    card.appendChild(subject);
  }

  const classification = payload.classification;
  if (classification) {
    const head = el('div', 'card-meta');
    head.appendChild(badge(classification.category));
    head.appendChild(confidenceNode(classification.confidence));
    if (payload.refused) head.appendChild(el('span', 'badge badge-refused', L.refused));
    card.appendChild(head);

    if (classification.reasoning) {
      const why = el('p', 'card-why', classification.reasoning);
      why.dir = 'auto';
      card.appendChild(why);
    }
  }

  // The trace is the evidence of autonomous multi-step tool use.
  const trace = Array.isArray(payload.trace) ? payload.trace : [];
  if (trace.length) {
    const steps = el('ol', 'trace');
    trace.forEach((step) => {
      const item = el('li', 'trace-step');
      item.appendChild(el('span', 'trace-tool', L[step.tool] || step.tool));
      if (step.detail) item.appendChild(el('span', 'trace-detail', step.detail));
      steps.appendChild(item);
    });
    card.appendChild(steps);
  }

  return card;
}

function pushActivity(payload) {
  const log = $('activityLog');
  const key = `${payload.email_id}:${payload.status || ''}`;
  if (seenActivity.has(key)) return; // reconnects must not duplicate rows
  seenActivity.add(key);

  const placeholder = log.querySelector('.empty');
  if (placeholder) placeholder.remove();

  log.insertBefore(activityCard(payload), log.firstChild);

  while (log.children.length > 40) log.removeChild(log.lastChild);
}

function connectStream() {
  if (eventSource) eventSource.close();
  eventSource = new EventSource(`${API}/api/polling/stream`);

  eventSource.addEventListener('open', () => {
    sseBackoff = 1000;
  });

  eventSource.addEventListener('poll_started', () => {
    $('activityPulse').hidden = false;
    announce(L.pollStarted);
  });

  eventSource.addEventListener('classification', (event) => {
    try {
      pushActivity(JSON.parse(event.data));
    } catch (_) {
      /* malformed frame; drop it rather than break the stream */
    }
  });

  eventSource.addEventListener('poll_complete', (event) => {
    $('activityPulse').hidden = true;
    let processed = 0;
    try {
      processed = JSON.parse(event.data).processed || 0;
    } catch (_) {
      /* ignore */
    }
    announce(`${L.pollComplete} — ${L.processedCount(processed)}`);
    refreshData();
  });

  eventSource.addEventListener('poll_error', (event) => {
    $('activityPulse').hidden = true;
    try {
      showError({ code: JSON.parse(event.data).reason });
    } catch (_) {
      showError({ code: 'generic_error' });
    }
  });

  eventSource.addEventListener('error', () => {
    // EventSource retries on its own, but only for network drops. A closed
    // stream needs an explicit reconnect with backoff.
    if (eventSource.readyState === EventSource.CLOSED) {
      setTimeout(connectStream, sseBackoff);
      sseBackoff = Math.min(sseBackoff * 2, 30000);
    }
  });
}

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

async function onSyncClick() {
  const btn = $('syncBtn');
  const label = btn.querySelector('.btn-label');
  btn.disabled = true;
  label.textContent = L.syncing;
  hideError();
  try {
    await api('/api/polling/trigger', { method: 'POST' });
    await refreshData();
  } catch (err) {
    showError(err);
  } finally {
    btn.disabled = false;
    label.textContent = L.syncNow;
  }
}

async function onPollToggle() {
  const btn = $('pollBtn');
  const running = btn.getAttribute('aria-pressed') === 'true';
  try {
    await api(running ? '/api/polling/stop' : '/api/polling/start', {
      method: 'POST',
    });
    setPollState(!running);
  } catch (err) {
    showError(err);
  }
}

function setPollState(running) {
  const btn = $('pollBtn');
  btn.setAttribute('aria-pressed', String(running));
  const span = btn.querySelector('span');
  span.dataset.i18n = running ? 'autoOn' : 'autoOff';
  span.textContent = running ? L.autoOn : L.autoOff;
}

async function refreshPollState() {
  try {
    const { running } = await api('/api/polling/status');
    setPollState(Boolean(running));
  } catch (_) {
    /* non-fatal */
  }
}

function refreshData() {
  return Promise.all([loadInbox(), loadAuto(), loadSuggested(), loadCalendar()]);
}

async function refreshAll() {
  await refreshAuth();
  await Promise.all([refreshData(), refreshPollState()]);
}

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------

function init() {
  let initial = 'en';
  try {
    initial = localStorage.getItem(LANG_KEY) || '';
  } catch (_) {
    /* ignore */
  }
  if (!I18N[initial]) {
    initial = (navigator.language || '').toLowerCase().startsWith('ar') ? 'ar' : 'en';
  }

  $('langBtn').addEventListener('click', () => {
    applyLanguage(lang === 'en' ? 'ar' : 'en');
    $('langBtn').focus(); // keep focus predictable after the layout mirrors
  });
  $('syncBtn').addEventListener('click', onSyncClick);
  $('pollBtn').addEventListener('click', onPollToggle);
  $('connectBtn').addEventListener('click', onConnectClick);
  $('bannerClose').addEventListener('click', hideError);

  applyLanguage(initial);
  connectStream();

  // Catches sign-in completing in the other tab.
  window.addEventListener('focus', refreshAuth);
}

document.addEventListener('DOMContentLoaded', init);
