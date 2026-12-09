'use strict';
const $ = s => document.querySelector(s);
const SCENARIOS = {
  mixed: 'Our daily settlement CSV has trailing spaces around order IDs like TX-4100 and 4 duplicate rows. Diagnose, repair safely, and verify totals against our ledger.',
  duplicate: 'Customers were double-charged by retry webhooks—deduplicate exact duplicate rows without losing valid orders, and verify totals.',
  mismatch: 'Order TX-4103 amount disagrees with the bank settlement ledger. Try permitted repairs and check if the batch can be safely released.',
  schema_drift: 'An international vendor export has formatted currency amounts, mixed date formats, duplicates, and no independent ledger yet. Profile and clean safe formats while reporting missing evidence.'
};
const CSV_EXAMPLE = 'order_id,amount,currency,order_date\nORD-101 ,"$1,250.00",USD,20/12/2026\nORD-101,"$1,250.00",USD,20/12/2026\nORD-102,"$2,400.00",USD,2026-12-21';
const FILE_KEYS = {
  source: 'Source batch (CSV / XLSX)',
  reference: 'Reference ledger (optional)',
  holdout: 'Holdout batch (optional)',
  holdref: 'Holdout reference (optional)'
};
let activeRun = null;
let activeUploadName = '';
let approved = false;
let timerId = null;
let serial = 0;
const sessionLog = [];

function escapeCsvCell(v) {
  const s = String(v);
  const safe = /^[\s]*[=+@\-\t\r]/.test(s) && !/^[-+]?\d+(\.\d+)?$/.test(s) ? "'" + s : s;
  return '"' + safe.replaceAll('"', '""') + '"';
}

function rowsToCsv(rows) {
  if (!rows || !rows.length) return '';
  const keys = Object.keys(rows[0]);
  return [keys, ...rows.map(r => keys.map(k => r[k]))].map(r => r.map(escapeCsvCell).join(',')).join('\r\n');
}

function exportCsvFilename(baseName, scenarioId) {
  const clean = String(baseName || '').replace(/\.(csv|xlsx)$/i, '').replace(/[^a-zA-Z0-9._-]/g, '-');
  if (clean) return clean + '-repaired.csv';
  if (scenarioId) return scenarioId + '-repaired.csv';
  return 'repaired.csv';
}

function sourceLabel(data) {
  if (data.source === 'gemini') return data.cached ? 'Gemini agent · cached' : 'Planned by Gemini agent';
  if (data.source === 'fallback') return 'Deterministic fallback';
  return 'Demo · deterministic';
}

function statusClass(status) {
  if (status === 'VERIFIED') return 'badge ok';
  if (status === 'REJECTED') return 'badge bad';
  return 'badge warn';
}

function announce(msg) {
  const node = $('#liveStatus');
  if (node) node.textContent = msg;
}

function recordAudit(eventText, datasetLabel) {
  sessionLog.unshift({time: new Date().toLocaleTimeString(), dataset: datasetLabel || 'Session', event: eventText});
  sessionLog.splice(60);
}

function el(parent, tag, text = '', cls = '') {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== '') node.textContent = text;
  parent.append(node);
  return node;
}

function formatNum(v) {
  return new Intl.NumberFormat(undefined, {maximumFractionDigits: 0}).format(v);
}

function animateNumber(node, target, suffix = '') {
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduced || typeof target !== 'number') {
    node.textContent = String(target) + suffix;
    return;
  }
  const start = performance.now();
  const dur = 380;
  function tick(now) {
    const p = Math.min(1, (now - start) / dur);
    const val = Math.round(target * (1 - Math.pow(1 - p, 3)));
    node.textContent = formatNum(val) + suffix;
    if (p < 1) requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

function stopTimer() {
  if (timerId) {
    clearInterval(timerId);
    timerId = null;
  }
}

function summarizeCheckCounts(data) {
  if (Array.isArray(data.checks_detail) && data.checks_detail.length) {
    const passed = data.checks_detail.filter(c => c.status === 'PASS').length;
    const notApplicable = data.checks_detail.filter(c => c.status === 'NOT_APPLICABLE').length;
    const applicable = data.checks_detail.length - notApplicable;
    const pct = Math.round((passed / Math.max(1, applicable)) * 100);
    const naSuffix = notApplicable ? ' · ' + notApplicable + ' not applicable' : '';
    return {
      passed,
      applicable,
      notApplicable,
      pct,
      kpiText: passed + ' / ' + applicable,
      headerText: passed + '/' + applicable + ' applicable checks passed' + naSuffix,
      calloutPrefix: passed + '/' + applicable + ' applicable checks passed' + naSuffix + '.'
    };
  }
  const vals = Object.values(data.after || {});
  const passed = vals.filter(Boolean).length;
  const applicable = vals.length;
  return {
    passed,
    applicable,
    notApplicable: 0,
    pct: Math.round((passed / Math.max(1, applicable)) * 100),
    kpiText: passed + ' / ' + applicable,
    headerText: passed + '/' + applicable + ' applicable checks passed',
    calloutPrefix: passed + '/' + applicable + ' applicable checks passed.'
  };
}

const FAILURE_HEADLINE_LABELS = {
  'Per-transaction amount reconciliation': 'amount mismatch',
  'Per-transaction date reconciliation': 'date mismatch',
  'Currency consistency': 'currency mismatch',
  'Amount-unit consistency': 'amount-unit mismatch',
  'Holdout verification': 'holdout verification failed',
  'Total reconciliation': 'total reconciliation failed',
  'Identifier completeness': 'missing transaction IDs',
  'Identifier uniqueness': 'duplicate transaction IDs',
  'Duplicate transaction handling': 'conflicting duplicate transactions',
  'Numeric amount validity': 'invalid amount values',
  'Date validity': 'invalid transaction dates',
  'Required-field completeness': 'missing required fields',
  'Schema compatibility': 'incompatible schema',
  'Reference coverage': 'reference coverage failed'
};

function summarizeRejectionHeadline(data, failing) {
  if (!failing) return data.headline || 'Export blocked.';
  const label = FAILURE_HEADLINE_LABELS[failing.name] || String(failing.name || failing.failure_reason || 'verification failed').toLowerCase();
  const recordId = Array.isArray(failing.affected_ids) && failing.affected_ids.length ? String(failing.affected_ids[0]) : '';
  return 'Export blocked: ' + label + (recordId ? ' on ' + recordId : '') + '.';
}

function summarizeOutcome(data) {
  const changes = Array.isArray(data.changes) ? data.changes : [];
  let dupes = 0;
  let trimmed = 0;
  let amounts = 0;
  let dates = 0;
  changes.forEach(c => {
    const action = String(c.action || '');
    if (!c.after || action.includes('Remove exact duplicates')) dupes += 1;
    if (action.includes('Trim identifier')) trimmed += 1;
    if (action.includes('Normalize amounts')) amounts += 1;
    if (action.includes('Standardize ISO dates')) dates += 1;
  });
  if (!changes.length && data.duplicates && Array.isArray(data.plan) && data.plan.includes('Remove exact duplicates')) {
    dupes = data.duplicates;
  }
  const parts = [];
  if (dupes) parts.push(dupes + ' duplicate row' + (dupes === 1 ? '' : 's') + ' removed');
  if (trimmed) parts.push(trimmed + ' ID' + (trimmed === 1 ? '' : 's') + ' corrected');
  if (amounts) parts.push(amounts + ' amount' + (amounts === 1 ? '' : 's') + ' normalized');
  if (dates) parts.push(dates + ' date' + (dates === 1 ? '' : 's') + ' standardized');

  const failing = Array.isArray(data.checks_detail)
    ? (data.checks_detail.find(c => c.status === 'FAIL' && c.blocking) ||
       data.checks_detail.find(c => (c.status === 'FAIL' || c.status === 'NEEDS_EVIDENCE') && c.failure_reason))
    : null;
  const headline = data.status === 'REJECTED'
    ? summarizeRejectionHeadline(data, failing)
    : (parts.length ? parts.join(', ') : (data.headline || 'Investigation complete'));
  const reason = failing ? failing.failure_reason : ((Array.isArray(data.issues) && data.issues[0] && data.issues[0].evidence) || data.summary || '');

  let detail;
  if (data.status === 'VERIFIED') {
    const holdText = data.holdout ? ' Separate holdout passed.' : '';
    detail = (parts.length ? 'Repaired totals match the reference ledger.' : 'Source totals match the reference ledger.') + holdText;
  } else if (data.status === 'PARTIALLY VERIFIED') {
    detail = 'Primary ledger matched, but full certification is blocked: ' + (reason || 'separate holdout or schema review pending.');
  } else if (data.status === 'REJECTED') {
    detail = 'Export blocked: ' + (reason || 'per-transaction invariants failed.') + ' Original rows preserved.';
  } else {
    detail = 'Missing or ambiguous evidence: ' + (reason || 'attach a reference ledger or clarify currency/unit/date metadata.');
  }
  return {headline, detail};
}

function summarizeTrace(data) {
  const trace = Array.isArray(data.trace) ? data.trace : [];
  const simSteps = trace.filter(s => s.tool === 'simulate_repair' || s.tool === 'Replay candidate');
  const hadFailedAttempt = trace.some(s => s.ok === false && s.tool !== 'Model fallback' && s.tool !== 'Planner recovery');
  const hadModelFallback = trace.some(s => s.tool === 'Model fallback');
  const hadRecovery = trace.some(s => s.tool === 'Planner recovery' || s.tool === 'Budget guard');
  const steps = [];
  if (trace.some(s => s.tool === 'inspect_and_profile' || s.tool === 'Inspect schema')) steps.push('Inspected batch');
  if (simSteps.length > 1 && hadFailedAttempt) {
    steps.push('Attempted repair');
    steps.push('Failed check');
    steps.push('Revised repair');
  } else if (simSteps.length) {
    steps.push('Simulated repair');
    if (hadFailedAttempt && data.status === 'REJECTED') steps.push('Failed check');
  }
  if (hadModelFallback) steps.push('Model fallback');
  if (hadRecovery) steps.push('Deterministic recovery');
  if (data.holdout === true) steps.push('Holdout passed');
  else if (data.holdout === false) steps.push('Holdout failed');
  else if (trace.some(s => s.tool === 'verify_holdout')) steps.push('Verification: ' + data.status);
  return {sourceText: sourceLabel(data), flowText: steps.join(' → ') || ('Verification: ' + data.status)};
}

function showEmpty() {
  stopTimer();
  const pane = $('#resultsPane');
  pane.replaceChildren();
  const box = el(pane, 'div', '', 'empty');
  el(box, 'span', '∿', 'emptyico').setAttribute('aria-hidden', 'true');
  el(box, 'h2', 'Your verified triage report will appear here');
  el(box, 'p', 'Click Run sample repair to inspect, clean, and verify Settlement drift with zero setup, or switch to AI agent / attach your own files.');
}

function showRunning(mode, hasFiles) {
  stopTimer();
  announce(mode === 'live' ? 'Running AI triage agent.' : 'Running deterministic triage tools.');
  const pane = $('#resultsPane');
  pane.replaceChildren();
  const card = el(pane, 'div', '', 'card');
  const bar = el(el(card, 'div', '', 'progresswrap'), 'div', '', 'progressbar');
  bar.parentNode.setAttribute('aria-hidden', 'true');
  const list = el(card, 'ol', '', 'timeline');
  list.setAttribute('aria-label', 'Agent progress');

  const s1 = el(list, 'li', '', 'titem');
  s1.dataset.state = 'done';
  el(s1, 'span', '✓', 'ticon').setAttribute('aria-hidden', 'true');
  const b1 = el(s1, 'div', '', 'tbody');
  el(b1, 'strong', 'Request validated & wrapped safely');
  el(b1, 'span', hasFiles ? 'Uploaded files bounded and queued for copy-only analysis' : 'Untrusted input isolated from tool authority');

  const s2 = el(list, 'li', '', 'titem');
  s2.dataset.state = 'run';
  el(s2, 'span', '•', 'ticon').setAttribute('aria-hidden', 'true');
  const b2 = el(s2, 'div', '', 'tbody');
  el(b2, 'strong', mode === 'live' ? 'Gemini agent orchestrating tools' : 'Running deterministic pipeline tools');
  el(b2, 'span', 'Profile schema → simulate repair → verify ledger & holdout');
  const meta = el(s2, 'span', '0.0 s', 'tmeta');

  const s3 = el(list, 'li', '', 'titem');
  s3.dataset.state = 'wait';
  el(s3, 'span', '3', 'ticon').setAttribute('aria-hidden', 'true');
  const b3 = el(s3, 'div', '', 'tbody');
  el(b3, 'strong', 'Assemble verified evidence');
  el(b3, 'span', 'Pending verification verdict');

  const started = performance.now();
  timerId = setInterval(() => {
    meta.textContent = ((performance.now() - started) / 1000).toFixed(1) + ' s';
  }, 150);
}

function showError(msg, canSuggestDemo) {
  stopTimer();
  announce('Could not complete triage: ' + msg);
  const pane = $('#resultsPane');
  pane.replaceChildren();
  const alert = el(pane, 'div', '', 'alert');
  alert.setAttribute('role', 'alert');
  el(alert, 'strong', 'Could not complete triage');
  el(alert, 'p', msg);
  if (canSuggestDemo) {
    el(alert, 'p', 'Tip: switch to Demo mode or attach a CSV file to run the full tool pipeline cleanly.', 'muted');
    const row = el(alert, 'div', '', 'actbar');
    const btn = el(row, 'button', 'Run in Demo mode instead →', 'btnghost');
    btn.type = 'button';
    btn.onclick = () => {
      document.querySelector('input[name="mode"][value="demo"]').checked = true;
      syncMode();
      $('#agentForm').requestSubmit();
    };
  }
}

function drawChart(parent, sets) {
  if (!sets || !sets[0] || !sets[0].length) {
    el(parent, 'p', 'Numeric amount column required to plot cumulative batch totals.', 'muted');
    return;
  }
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 500 165');
  svg.setAttribute('class', 'chart');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'Cumulative ledger amounts for source, repaired candidate, and reference');
  parent.append(svg);
  const node = (tag, attrs) => {
    const n = document.createElementNS(ns, tag);
    Object.entries(attrs).forEach(([k, v]) => n.setAttribute(k, v));
    svg.append(n);
    return n;
  };
  const lo = Math.min(0, ...sets.flat());
  const hi = Math.max(1, ...sets.flat());
  const x = t => 54 + 432 * t;
  const y = v => 130 - 110 * (v - lo) / (hi - lo);
  const fmt = new Intl.NumberFormat(undefined, {notation: 'compact', maximumFractionDigits: 1});
  for (let i = 0; i < 4; i++) {
    const val = lo + (hi - lo) * i / 3;
    node('line', {x1:52, x2:488, y1:y(val), y2:y(val), stroke:'currentColor', opacity:'.14', 'stroke-dasharray':'3 4'});
    node('text', {x:46, y:y(val) + 4, 'text-anchor':'end', fill:'currentColor', opacity:'.6', 'font-size':'10.5'}).textContent = fmt.format(val);
  }
  const colors = ['var(--chart-src)', 'var(--chart-cand)', 'var(--chart-ref)'];
  sets.forEach((vals, idx) => {
    if (!vals.length) return;
    const d = vals.map((v, i) => (i ? 'L' : 'M') + x(vals.length > 1 ? i / (vals.length - 1) : 0) + ',' + y(v)).join(' ');
    node('path', {d, fill:'none', stroke:colors[idx], 'stroke-width':idx === 2 ? '2' : '3', 'stroke-dasharray':idx === 2 ? '4 4' : 'none'});
  });
  const leg = el(parent, 'div', '', 'legend');
  const labels = [['Source', ''], ['Candidate', 'cand'], ['Reference', 'ref']];
  sets.forEach((vals, idx) => {
    if (vals.length) el(leg, 'span', labels[idx][0] + ': ' + fmt.format(vals.at(-1)), 'lg ' + labels[idx][1]);
  });
}

function buildTable(parent, headers, rows) {
  const wrap = el(parent, 'div', '', 'scroll');
  const tbl = el(wrap, 'table');
  const head = tbl.createTHead().insertRow();
  headers.forEach(h => el(head, 'th', h).scope = 'col');
  const body = tbl.createTBody();
  rows.forEach(r => {
    const tr = body.insertRow();
    r.forEach(v => el(tr, 'td', String(v)));
  });
}

function downloadFile(name, content, mime) {
  const url = URL.createObjectURL(new Blob([content], {type: mime}));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderAuditContents(auditCountNode, auditBodyNode) {
  auditCountNode.textContent = sessionLog.length + ' events';
  auditBodyNode.replaceChildren();
  if (sessionLog.length) {
    buildTable(auditBodyNode, ['Time', 'Dataset', 'Event'], sessionLog.map(x => [x.time, x.dataset, x.event]));
  } else {
    el(auditBodyNode, 'p', 'No audit events recorded yet.', 'muted');
  }
}

function renderSummaryCard(stack, data) {
  const summary = el(stack, 'div', '', 'card summarycard');
  const badges = el(summary, 'div', '', 'badges');
  el(badges, 'span', data.status, statusClass(data.status));
  el(badges, 'span', sourceLabel(data), 'badge');
  if (data.dataset_name) el(badges, 'span', data.dataset_name, 'badge');
  const outcome = summarizeOutcome(data);
  const h2 = el(summary, 'h2', outcome.headline);
  h2.id = 'resultHeading';
  h2.tabIndex = -1;
  el(summary, 'p', outcome.detail);
  if (data.next_actions && data.next_actions.length) {
    const ul = el(summary, 'ul', '', 'nextlist');
    data.next_actions.forEach(a => el(ul, 'li', a));
  }
  return h2;
}

function renderKpiStrip(stack, data, counts) {
  const kpis = el(stack, 'div', '', 'kpis');
  const k1 = el(kpis, 'div', '', 'kpi');
  el(k1, 'span', 'Source rows');
  animateNumber(el(k1, 'strong', '0'), data.records);
  const k2 = el(kpis, 'div', '', 'kpi');
  el(k2, 'span', 'Duplicates caught');
  animateNumber(el(k2, 'strong', '0'), data.duplicates);
  const k3 = el(kpis, 'div', '', 'kpi');
  el(k3, 'span', 'Checks passed');
  el(k3, 'strong', counts.kpiText);
  const k4 = el(kpis, 'div', '', 'kpi');
  el(k4, 'span', 'Separate holdout');
  el(k4, 'strong', data.holdout === null ? 'Not supplied' : data.holdout ? 'Passed' : 'Failed');
}

function renderChartAndChecks(stack, data, counts) {
  const grid = el(stack, 'div', '', 'grid2');
  const chartCard = el(grid, 'div', '', 'card');
  const chHead = el(chartCard, 'div', '', 'cardhead');
  el(chHead, 'h3', 'Cumulative ledger totals');
  el(chHead, 'span', data.elapsed + ' ms');
  drawChart(chartCard, data.series);

  const verCard = el(grid, 'div', '', 'card');
  const vHead = el(verCard, 'div', '', 'cardhead');
  el(vHead, 'h3', 'Verification checks');
  el(vHead, 'span', counts.headerText);
  const meter = el(verCard, 'div', '', 'meter');
  meter.setAttribute('role', 'progressbar');
  meter.setAttribute('aria-label', 'Applicable verification checks passed');
  meter.setAttribute('aria-valuemin', '0');
  meter.setAttribute('aria-valuemax', '100');
  meter.setAttribute('aria-valuenow', String(counts.pct));
  el(meter, 'div').style.width = counts.pct + '%';
  if (Array.isArray(data.checks_detail) && data.checks_detail.length) {
    data.checks_detail.forEach(item => {
      const row = el(verCard, 'div', '', 'chk');
      const left = el(row, 'span', item.name);
      if (item.failure_reason && item.status !== 'NOT_APPLICABLE') left.title = item.failure_reason;
      const st = item.status;
      if (st === 'PASS') el(row, 'span', '✓ Pass', 'pass');
      else if (st === 'FAIL') el(row, 'span', '× Fail', 'fail');
      else if (st === 'NEEDS_EVIDENCE') el(row, 'span', 'Needs evidence', 'na');
      else el(row, 'span', 'N/A', 'na');
    });
    return;
  }
  Object.entries(data.after).forEach(([label, ok]) => {
    const row = el(verCard, 'div', '', 'chk');
    el(row, 'span', label);
    const needsRef = !data.has_reference && ['Reference coverage', 'Per-order reconciliation', 'Total reconciliation'].includes(label);
    el(row, 'span', needsRef ? 'No reference' : ok ? '✓ Pass' : '× Fail', needsRef ? 'na' : ok ? 'pass' : 'fail');
  });
}

function renderRepairCard(stack, data, counts) {
  const repCard = el(stack, 'div', '', 'card');
  const rHead = el(repCard, 'div', '', 'cardhead');
  el(rHead, 'h3', 'Proposed repair & safe export');
  el(rHead, 'span', (data.plan && data.plan.length) ? data.plan.join(' → ') : 'No edits applied');

  const statusCallout = el(repCard, 'div', '', 'callout');
  if (data.status === 'VERIFIED') {
    statusCallout.className = 'callout ok';
    statusCallout.textContent = approved
      ? 'Export approved for this session copy. Original source data stays unmodified.'
      : counts.calloutPrefix + ' Separate holdout passed. Approve export to download the repaired CSV.';
  } else if (data.status === 'REJECTED') {
    statusCallout.className = 'callout bad';
    statusCallout.textContent = 'Export locked: blocking currency, date, unit, or ledger invariant failed. Original data was preserved.';
  } else {
    statusCallout.textContent = 'Export locked until missing evidence (reference ledger, currency, unit, date locale, or schema confirmation) is supplied.';
  }

  if (data.changes && data.changes.length) {
    buildTable(repCard, ['Row', 'Record', 'Action', 'Details'], data.changes.map(c => {
      if (!c.after) return [c.row, c.record_id || Object.values(c.before)[0], c.action || 'Remove duplicate', c.reason || 'Removed exact duplicate'];
      const changed = (c.changed_fields && c.changed_fields.length)
        ? c.changed_fields
        : Object.keys(c.before).filter(x => c.before[x] !== c.after[x]);
      const diffText = changed.map(k => k + ': ' + JSON.stringify(c.before[k]) + ' → ' + JSON.stringify(c.after[k])).join('; ');
      return [c.row, c.record_id || Object.values(c.before)[0], c.action || 'Normalize copy', diffText || c.reason || 'Updated copy'];
    }));
  }

  const bar = el(repCard, 'div', '', 'actbar');
  const approveBtn = el(bar, 'button', approved ? 'Revoke approval' : 'Approve export', approved ? 'btnghost' : 'btnprimary');
  approveBtn.type = 'button';
  approveBtn.disabled = data.status !== 'VERIFIED';
  const dlBtn = el(bar, 'button', 'Download repaired CSV', 'btnghost');
  dlBtn.type = 'button';
  dlBtn.disabled = !approved || !data.output || !data.output.length;
  return {bar, approveBtn, dlBtn, statusCallout};
}

function renderTraceAndDataBoxes(stack, data) {
  const traceSummary = summarizeTrace(data);
  const traceStrip = el(stack, 'div', '', 'tracesummary');
  el(traceStrip, 'span', traceSummary.sourceText, 'badge');
  el(traceStrip, 'span', traceSummary.flowText, 'traceflow');

  const traceBox = el(stack, 'details', '', 'tracebox');
  const traceSum = el(traceBox, 'summary');
  el(traceSum, 'span', 'Agent execution trace');
  const tokText = data.tokens ? ' · ' + data.tokens + ' tokens' : '';
  el(traceSum, 'span', (data.trace ? data.trace.length : 0) + ' steps · ' + data.elapsed + ' ms' + tokText, 'muted');
  const traceBody = el(traceBox, 'div', '', 'tracebody');
  const ol = el(traceBody, 'ol', '', 'timeline');
  (data.trace || []).forEach((step, idx) => {
    const li = el(ol, 'li', '', 'titem');
    li.dataset.state = step.ok === false ? 'fail' : 'done';
    el(li, 'span', step.ok === false ? '!' : String(idx + 1), 'ticon');
    const tb = el(li, 'div', '', 'tbody');
    el(tb, 'strong', step.tool);
    el(tb, 'span', step.summary || step.message || '');
    el(li, 'span', step.ms + ' ms', 'tmeta');
  });
  const auditBtn = el(traceBody, 'button', 'Download audit report (JSON)', 'btnghost');
  auditBtn.type = 'button';
  auditBtn.onclick = () => downloadFile('pipeline-audit.json', JSON.stringify({
    status: data.status, source: data.source, model: data.model, contract: data.contract, plan: data.plan,
    checks_detail: data.checks_detail, issues: data.issues, changes: data.changes,
    before: data.before, after: data.after, holdout: data.holdout,
    holdout_provenance: data.holdout_provenance, trace: data.trace
  }, null, 2), 'application/json');

  const dataBox = el(stack, 'details', '', 'tracebox');
  const dataSum = el(dataBox, 'summary');
  el(dataSum, 'span', 'Source schema & preview');
  el(dataSum, 'span', (data.profile ? data.profile.length : 0) + ' columns', 'muted');
  const dataBody = el(dataBox, 'div', '', 'tracebody');
  if (data.profile && data.profile.length) buildTable(dataBody, ['Column', 'Type', 'Empty cells'], data.profile.map(c => [c.name, c.type, c.missing]));
  if (data.issues && data.issues.length) buildTable(dataBody, ['Review finding', 'Evidence'], data.issues.map(i => [i.issue, i.evidence]));
  if (data.preview && data.preview.length && data.profile) {
    const cols = data.profile.map(c => c.name);
    buildTable(dataBody, cols, data.preview.map(r => cols.map(k => r[k] || '—')));
  }

  const auditBox = el(stack, 'details', '', 'tracebox');
  const auditSum = el(auditBox, 'summary');
  el(auditSum, 'span', 'Session audit log');
  const auditCount = el(auditSum, 'span', '', 'muted');
  const auditBody = el(auditBox, 'div', '', 'tracebody');
  renderAuditContents(auditCount, auditBody);
  return {auditCount, auditBody};
}

function wireExportHandlers(data, counts, controls, audit) {
  const {bar, approveBtn, dlBtn, statusCallout} = controls;
  const {auditCount, auditBody} = audit;
  dlBtn.onclick = () => {
    if (!data.output || !data.output.length) return;
    const csvName = exportCsvFilename(activeUploadName, data.scenario_id);
    downloadFile(csvName, rowsToCsv(data.output), 'text/csv');
    recordAudit('Downloaded ' + csvName, data.scenario_id || 'Dataset');
    renderAuditContents(auditCount, auditBody);
  };
  if (data.regression_test) {
    const regBtn = el(bar, 'button', 'Download regression test for this repository', 'btnghost');
    regBtn.type = 'button';
    regBtn.onclick = () => {
      downloadFile('regression.py', data.regression_test, 'text/x-python');
      recordAudit('Downloaded regression.py', data.scenario_id || 'Dataset');
      renderAuditContents(auditCount, auditBody);
    };
  }
  if (data.status !== 'VERIFIED') {
    const attachBtn = el(bar, 'button', 'Attach reference ledger', 'btnghost');
    attachBtn.type = 'button';
    attachBtn.onclick = () => {
      $('#uploadBox').open = true;
      $('#uploadBox').scrollIntoView({behavior: 'smooth', block: 'center'});
    };
  }
  approveBtn.onclick = () => {
    approved = !approved;
    approveBtn.textContent = approved ? 'Revoke approval' : 'Approve export';
    approveBtn.className = approved ? 'btnghost' : 'btnprimary';
    dlBtn.disabled = !approved || !activeRun || !activeRun.output || !activeRun.output.length;
    statusCallout.textContent = approved
      ? 'Export approved for this session copy. Original source data stays unmodified.'
      : counts.calloutPrefix + ' Separate holdout passed. Approve export to download the repaired CSV.';
    recordAudit(approved ? 'Export approved' : 'Approval revoked', activeRun.scenario_id || 'Dataset');
    renderAuditContents(auditCount, auditBody);
    announce(approved ? 'Export approved. Download repaired CSV is enabled.' : 'Export approval revoked.');
  };
}

function renderResults(data) {
  stopTimer();
  activeRun = data;
  announce('Triage complete: ' + data.status);
  const pane = $('#resultsPane');
  pane.replaceChildren();
  const stack = el(pane, 'div', '', 'stack');
  const h2 = renderSummaryCard(stack, data);
  const counts = summarizeCheckCounts(data);
  renderKpiStrip(stack, data, counts);
  renderChartAndChecks(stack, data, counts);
  const controls = renderRepairCard(stack, data, counts);
  const audit = renderTraceAndDataBoxes(stack, data);
  wireExportHandlers(data, counts, controls, audit);
  h2.focus();
}

function syncMode() {
  const mode = document.querySelector('input[name="mode"]:checked').value;
  $('#demoPane').hidden = mode !== 'demo';
  $('#livePane').hidden = mode !== 'live';
  const btn = $('#runBtn');
  if (btn && !btn.disabled) btn.textContent = mode === 'demo' ? 'Run sample repair' : 'Run AI agent';
  $('#modeNote').textContent = mode === 'demo'
    ? 'Demo fixtures run through the exact same verification tools with zero API calls.'
    : 'AI mode uses Gemini function calling (max 6 turns) and falls back deterministically on outage.';
}

async function runUploadedFiles(mode) {
  const id = ++serial;
  const payload = {
    planner: mode === 'live' ? 'gemini' : 'local',
    goal: $('#goalInput').value.trim()
  };
  for (const key of Object.keys(FILE_KEYS)) {
    const f = $('#file_' + key).files[0];
    if (!f) continue;
    if (f.size > 524288) throw Error('Each uploaded file must be under 512 KiB.');
    const bytes = new Uint8Array(await f.arrayBuffer());
    let raw = '';
    for (let i = 0; i < bytes.length; i += 8192) raw += String.fromCharCode(...bytes.subarray(i, i + 8192));
    payload[key] = {name: f.name, data: btoa(raw)};
  }
  const resp = await fetch('/api/investigate', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  });
  const result = await resp.json().catch(() => ({}));
  if (!resp.ok) throw Error(result.error || 'Could not parse uploaded dataset.');
  if (id === serial) {
    approved = false;
    activeUploadName = payload.source.name;
    recordAudit('Uploaded · ' + result.status + ' (' + result.source + ')', payload.source.name);
    renderResults(result);
  }
}

async function handleSubmit(ev) {
  ev.preventDefault();
  const mode = document.querySelector('input[name="mode"]:checked').value;
  const hasSourceFile = Boolean($('#file_source').files[0]);
  const btn = $('#runBtn');
  btn.disabled = true;
  btn.textContent = 'Agent is running…';
  approved = false;
  activeUploadName = '';
  showRunning(mode, hasSourceFile);
  try {
    if (hasSourceFile) {
      await runUploadedFiles(mode);
      return;
    }
    const id = ++serial;
    let body;
    if (mode === 'demo') {
      const sid = document.querySelector('input[name="scenario"]:checked').value;
      body = {goal: SCENARIOS[sid], scenario_id: sid, mode: 'demo'};
    } else {
      const goal = $('#goalInput').value.trim();
      if (goal.length < 3) throw Error('Describe your pipeline issue in at least 3 characters, or try an example.');
      body = {goal, mode: 'live'};
    }
    const resp = await fetch('/api/triage', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw Error(data.error || 'Triage request failed.');
    if (id === serial) {
      recordAudit('Triage · ' + data.status + ' (' + data.source + ')', data.scenario_id || 'Custom');
      renderResults(data);
    }
  } catch (err) {
    showError(err.message || 'Triage unavailable.', mode === 'live');
  } finally {
    btn.disabled = false;
    const finalMode = document.querySelector('input[name="mode"]:checked').value;
    btn.textContent = finalMode === 'demo' ? 'Run sample repair' : 'Run AI agent';
  }
}

async function loadMethodology() {
  const root = $('#methodContent');
  if (root.childElementCount) return;
  const arch = el(root, 'div', '', 'card');
  el(arch, 'h2', 'Bounded autonomous loop');
  const ul1 = el(arch, 'ul', '', 'methodlist');
  [
    'Understand: validates prompts or inline CSVs, wraps untrusted text in <untrusted_request> tags, and rejects off-domain prompts with HTTP 422.',
    'Plan & Select: Gemini function calling (max 6 turns, 12s timeout) chooses tools from an allowlist.',
    'Execute on Copy: repairs run only on an isolated copy (Trim identifier, Normalize amounts, Standardize ISO dates, Remove exact duplicates).',
    'Adapt & Recover: primary model failure retries on fallback model, then falls back deterministically.',
    'Verify Independently: 14 primary & separate-holdout invariants (currency, unit, date, ID, amount, duplicates) decide VERIFIED, REJECTED, or NEEDS EVIDENCE.'
  ].forEach(t => el(ul1, 'li', t));

  const sec = el(root, 'div', '', 'card');
  el(sec, 'h2', 'Safety & verification invariants');
  const ul2 = el(sec, 'ul', '', 'methodlist');
  [
    'Zero client-side secrets: GEMINI_API_KEY stays strictly on the server.',
    'Unsupported-claim guard: submit_report rejects VERIFIED wording if deterministic verification failed.',
    'Upload hardening: 512 KiB max, 2,000 rows, XML entity/DOCTYPE rejection for XLSX files.',
    'Transport & browser security: strict CSP across responses including 401/405, X-Frame-Options DENY, COOP, proxy-aware rate limits, and CSV formula escaping.'
  ].forEach(t => el(ul2, 'li', t));

  const benchCard = el(root, 'div', '', 'card full');
  el(benchCard, 'h2', 'Measured benchmark');
  try {
    const resp = await fetch('/api/benchmark');
    if (!resp.ok) throw Error();
    const b = await resp.json();
    el(benchCard, 'p', 'Measured locally across ' + b.fixture_cases + ' reconciliation fixtures and 3 triage execution modes:', 'muted');
    if (b.triage_modes) {
      buildTable(benchCard, ['Mode', 'Completion', 'Verified accuracy', 'False success', 'Mean tool calls', 'Latency (ms)', 'Tokens'],
        b.triage_modes.map(m => [m.mode, m.task_completion_rate, m.verified_accuracy, m.false_success_rate, m.mean_tool_calls, m.mean_latency_ms, m.total_tokens]));
    }
  } catch {
    el(benchCard, 'p', 'Run python benchmark.py to generate benchmark-results.json.', 'muted');
  }
}

function applyTheme(light) {
  if (light) {
    document.documentElement.setAttribute('data-theme', 'light');
    $('#themeLabel').textContent = 'Dark theme';
    $('#themeBtn').setAttribute('aria-pressed', 'true');
  } else {
    document.documentElement.removeAttribute('data-theme');
    $('#themeLabel').textContent = 'Light theme';
    $('#themeBtn').setAttribute('aria-pressed', 'false');
  }
}

if (typeof document !== 'undefined') {
  document.querySelectorAll('input[name="mode"]').forEach(r => r.onchange = syncMode);
  $('#goalInput').oninput = () => { $('#goalCount').textContent = $('#goalInput').value.length + '/600'; };
  $('#useExample').onclick = () => {
    $('#goalInput').value = SCENARIOS.mixed;
    $('#goalCount').textContent = $('#goalInput').value.length + '/600';
  };
  $('#useCsvExample').onclick = () => {
    $('#goalInput').value = CSV_EXAMPLE;
    $('#goalCount').textContent = $('#goalInput').value.length + '/600';
  };

  Object.entries(FILE_KEYS).forEach(([k, label]) => {
    const lbl = el($('#filefields'), 'label');
    lbl.setAttribute('for', 'file_' + k);
    el(lbl, 'span', label);
    const inp = el(lbl, 'input');
    inp.type = 'file';
    inp.id = 'file_' + k;
    inp.accept = '.csv,.xlsx';
  });
  $('#clearFiles').onclick = () => {
    Object.keys(FILE_KEYS).forEach(k => { $('#file_' + k).value = ''; });
    activeUploadName = '';
  };

  $('#agentForm').onsubmit = handleSubmit;

  document.querySelectorAll('.navbtn[data-view]').forEach(btn => {
    btn.onclick = () => {
      const view = btn.dataset.view;
      document.querySelectorAll('.navbtn[data-view]').forEach(b => {
        const active = b.dataset.view === view;
        b.classList.toggle('active', active);
        if (active) b.setAttribute('aria-current', 'page');
        else b.removeAttribute('aria-current');
      });
      $('#viewTriage').hidden = view !== 'triage';
      $('#viewMethodology').hidden = view !== 'methodology';
      if (view === 'methodology') {
        loadMethodology();
        $('#methodHeading').focus();
      } else {
        $('#triageHeading').focus();
      }
    };
  });

  $('#themeBtn').onclick = () => {
    const nextLight = document.documentElement.getAttribute('data-theme') !== 'light';
    applyTheme(nextLight);
    try { localStorage.setItem('lg-theme', nextLight ? 'light' : 'dark'); } catch {}
  };

  let savedTheme = null;
  try { savedTheme = localStorage.getItem('lg-theme'); } catch {}
  const prefersLight = typeof window !== 'undefined' && window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches;
  applyTheme(savedTheme ? savedTheme === 'light' : prefersLight);

  syncMode();
  showEmpty();
}

if (typeof module === 'object' && module.exports) {
  module.exports = {
    escapeCsvCell, rowsToCsv, exportCsvFilename, sourceLabel, statusClass,
    summarizeCheckCounts, summarizeOutcome, summarizeTrace, SCENARIOS, CSV_EXAMPLE
  };
}
