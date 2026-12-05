'use strict';

// Decision logic for 243. WHMCS - Email Health Monitor.
//
// Why this exists (#1879): WHMCS sent no email for two weeks (2026-11-21 to
// 2026-12-05) because its Microsoft Graph mail connection was refused as
// "Unauthorized". 598 sends failed, including ticket replies to charities, and
// nothing noticed: WHMCS records each failure in its Activity Log and tells
// nobody (the failure notice is itself an email).
//
// The workflow reads the newest Activity Log rows matching two phrases and
// hands them here:
//   - "Email Sending Failed"  one row per failed send
//   - "Email Sent to"         one row per successful send
//
// PRIVACY: this repository is public. Activity Log descriptions carry
// recipient names and message subjects, so NOTHING from a description is
// copied into the report except a failure REASON reduced by `reasonOf` to a
// short, address-free label. Counts and timestamps only otherwise.

const MARKER = '<!-- whmcs-email-health-monitor -->';
const ISSUE_TITLE = '🚨 WHMCS email is failing to send';
const ISSUE_LABELS = ['priority: high', 'agentic-os', 'whmcs'];

// Rows older than this are ignored. The monitor runs daily; 30h leaves room
// for a late run and for the few hours WHMCS's log clock may differ from UTC.
const WINDOW_HOURS = 30;
// One stray failure (a bad recipient address) is not an outage.
const FAILURE_THRESHOLD = 3;
// The workflow asks for this many rows per phrase. A full page of in-window
// rows means "at least this many".
const PAGE_SIZE = 250;

const FAILED_RE = /Email Sending Failed/i;
const SENT_RE = /^Email Sent to\b/i;

function parseLogDate(value) {
  // WHMCS returns "YYYY-MM-DD HH:MM:SS" with no zone; read it as UTC.
  if (typeof value !== 'string') return null;
  const m = value.trim().match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/);
  if (!m) return null;
  const t = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]);
  return Number.isNaN(t) ? null : t;
}

function reasonOf(description) {
  // "… Email Sending Failed: Unauthorized (Subject: …)" -> "Unauthorized".
  // Everything from "(Subject:" on is dropped; addresses and long tails are
  // removed so no recipient or message text can reach a public issue.
  const text = String(description || '');
  // The phrase can repeat ("Email Sending Failed - Email Sending Failed: X"),
  // so read what follows its LAST occurrence.
  const parts = text.split(/Email Sending Failed/i);
  if (parts.length < 2) return 'unknown';
  let tail = parts[parts.length - 1];
  const cut = tail.indexOf('(Subject:');
  if (cut >= 0) tail = tail.slice(0, cut);
  tail = tail
    .replace(/[\w.+-]+@[\w.-]+/g, '[address]')
    .replace(/https?:\/\/\S+/g, '[url]')
    .replace(/[^A-Za-z0-9 .,:'[\]-]/g, ' ')
    .replace(/^[\s:-]+/, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (!tail) return 'unknown';
  return tail.length > 60 ? `${tail.slice(0, 60)}…` : tail;
}

function analyze({ failed, sent, fetchError, now, windowHours, threshold, pageSize }) {
  const nowMs = Date.parse(now);
  if (Number.isNaN(nowMs)) throw new Error(`analyze: invalid now: ${now}`);
  const hours = windowHours || WINDOW_HOURS;
  const limit = threshold || FAILURE_THRESHOLD;
  const page = pageSize || PAGE_SIZE;
  const since = nowMs - hours * 3600 * 1000;

  const result = {
    windowHours: hours,
    threshold: limit,
    failures: 0,
    failuresCapped: false,
    sent: 0,
    sentCapped: false,
    reasons: {},
    firstFailure: null,
    lastFailure: null,
    lastSent: null,
    unverifiable: null,
    status: 'healthy',
    hasFinding: false,
  };

  // A read that could not be evaluated must never render as healthy.
  if (fetchError) {
    result.unverifiable = String(fetchError).slice(0, 300);
  } else if (!Array.isArray(failed) || !Array.isArray(sent)) {
    result.unverifiable = 'the Activity Log response was not a list';
  }
  if (result.unverifiable) {
    result.status = 'unverifiable';
    result.hasFinding = true;
    return result;
  }

  let undated = 0;
  const inWindow = (rows, re) => {
    const kept = [];
    for (const row of rows) {
      const description = row && row.description;
      if (typeof description !== 'string' || !re.test(description)) continue;
      const t = parseLogDate(row.date);
      if (t === null) {
        undated += 1;
        continue;
      }
      // Rows stamped a few hours "ahead" (log clock not UTC) still count.
      if (t >= since) kept.push({ t, description });
    }
    return kept;
  };

  const failedRows = inWindow(failed, FAILED_RE);
  const sentRows = inWindow(sent, SENT_RE);

  if (undated > 0 && failedRows.length === 0 && sentRows.length === 0) {
    result.unverifiable = `${undated} Activity Log row(s) had no readable date`;
    result.status = 'unverifiable';
    result.hasFinding = true;
    return result;
  }

  result.failures = failedRows.length;
  result.failuresCapped = failedRows.length >= page;
  result.sent = sentRows.length;
  result.sentCapped = sentRows.length >= page;
  for (const row of failedRows) {
    const reason = reasonOf(row.description);
    result.reasons[reason] = (result.reasons[reason] || 0) + 1;
  }
  const iso = (t) => new Date(t).toISOString().replace('.000Z', 'Z');
  if (failedRows.length) {
    result.firstFailure = iso(Math.min(...failedRows.map((r) => r.t)));
    result.lastFailure = iso(Math.max(...failedRows.map((r) => r.t)));
  }
  if (sentRows.length) result.lastSent = iso(Math.max(...sentRows.map((r) => r.t)));

  if (result.failures >= limit) {
    // Failing with nothing delivered is an outage; failing beside deliveries
    // is a partial problem (one template, one recipient domain).
    result.status = result.sent === 0 ? 'outage' : 'degraded';
    result.hasFinding = true;
  } else if (result.sent === 0) {
    // No successful send in the whole window. A working WHMCS mails invoices
    // and reports every day, so silence is a finding too: either nothing is
    // being sent or this monitor is not seeing the newest rows.
    result.status = 'silent';
    result.hasFinding = true;
  }
  return result;
}

function count(n, capped) {
  return capped ? `${n}+` : String(n);
}

function summary(a) {
  if (a.status === 'unverifiable') return `UNVERIFIABLE: ${a.unverifiable}`;
  return `${a.status}: ${count(a.failures, a.failuresCapped)} failed, ${count(a.sent, a.sentCapped)} sent in the last ${a.windowHours}h`;
}

function renderBody(a, nowIso, runUrl) {
  const lines = [MARKER, ''];
  if (a.status === 'unverifiable') {
    lines.push(
      '## The WHMCS email check could not run',
      '',
      `The monitor could not read the WHMCS Activity Log: \`${a.unverifiable}\`.`,
      '',
      'This is **not** a statement that email is failing. It means nobody is watching, which is how the 2026-11-21 outage (#1879) went unnoticed for two weeks.',
    );
  } else if (a.status === 'silent') {
    lines.push(
      '## WHMCS logged no successful email in the last day',
      '',
      `The Activity Log shows **0 successful** and **${count(a.failures, a.failuresCapped)} failed** sends in the last ${a.windowHours} hours. A working WHMCS sends invoices and reports every day.`,
      '',
      'Check WHMCS admin > System Logs > Activity Log for `Email Sent to` rows, send a test from General Settings > Mail > Configure Mail Provider > Test Configuration, and confirm the WHMCS cron is running (Automation Status).',
    );
  } else {
    const head =
      a.status === 'outage'
        ? '## WHMCS is not sending email'
        : '## Some WHMCS email is failing to send';
    lines.push(
      head,
      '',
      `In the last ${a.windowHours} hours WHMCS logged **${count(a.failures, a.failuresCapped)} failed** and **${count(a.sent, a.sentCapped)} successful** sends.`,
      '',
      '| Failure reason | Count |',
      '| --- | --- |',
    );
    const reasons = Object.entries(a.reasons).sort((x, y) => y[1] - x[1]);
    for (const [reason, n] of reasons.slice(0, 10)) lines.push(`| ${reason} | ${n} |`);
    lines.push(
      '',
      `- First failure in window: ${a.firstFailure || 'n/a'}`,
      `- Latest failure: ${a.lastFailure || 'n/a'}`,
      `- Latest successful send: ${a.lastSent || 'none in window'}`,
      '',
      '### What to do',
      '',
      '- `Unauthorized` or another sign-in error: in WHMCS admin open General Settings > Mail > Configure Mail Provider, press **Connect**, sign in to Microsoft, Save, then Test Configuration. If Connect fails, check the client secret expiry on the Entra app WHMCS uses.',
      '- Anything else: read the full entries in WHMCS admin under System Logs > Activity Log (search `Email Sending Failed`).',
      '- Ticket replies, welcome and verification emails that failed are **not** retried by WHMCS. Resend the ones that matter once mail works.',
    );
  }
  lines.push(
    '',
    `_Checked ${nowIso}${runUrl ? ` ([run](${runUrl}))` : ''}. Managed by 243. WHMCS - Email Health Monitor; this issue updates daily and closes itself when sends recover. Recipients and subjects are deliberately not shown here._`,
  );
  return lines.join('\n');
}

function findRollingIssue(issues) {
  // The issues listing also returns pull requests; never select one, because
  // the caller can close whatever this returns (#980).
  return (
    (issues || []).find(
      (i) => i && !i.pull_request && typeof i.body === 'string' && i.body.includes(MARKER),
    ) || null
  );
}

module.exports = {
  MARKER,
  ISSUE_TITLE,
  ISSUE_LABELS,
  WINDOW_HOURS,
  FAILURE_THRESHOLD,
  PAGE_SIZE,
  parseLogDate,
  reasonOf,
  analyze,
  summary,
  renderBody,
  findRollingIssue,
};
