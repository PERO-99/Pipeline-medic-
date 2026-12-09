'use strict';
const el = id => document.getElementById(id);
const add = (parent, tag, text, cls) => {
  const node = document.createElement(tag);
  node.textContent = text;
  if (cls) node.className = cls;
  parent.append(node);
  return node;
};
let cases = {};

function formatAmount(paise) {
  return '₹' + (paise / 100).toLocaleString('en-IN', {minimumFractionDigits:2, maximumFractionDigits:2});
}

function addMetric(parent, label, value) {
  const card = add(parent, 'div', '', 'metric');
  add(card, 'span', label);
  add(card, 'strong', value);
}

function setStatus(text, state) {
  const status = el('status');
  status.textContent = text;
  if (state) status.dataset.state = state;
  else delete status.dataset.state;
}

function resetReport() {
  el('description').textContent = cases[el('incident').value]?.[1] || '';
  el('details').replaceChildren();
  setStatus('Ready to diagnose this batch.');
}

async function init() {
  const response = await fetch('/api/cases');
  if (!response.ok) throw Error();
  cases = await response.json();
  for (const [key, [name]] of Object.entries(cases)) el('incident').add(new Option(name, key));
  resetReport();
}

function render(result) {
  const panel = el('details');
  const state = result.status === 'Verified repair' ? 'verified' : (result.status === 'Needs evidence' ? 'evidence' : 'error');
  setStatus(result.status + ' · ' + (result.mode === 'live' ? 'Live Gemini' : 'Local replay'), state);
  const before = result.before;
  const after = result.after;
  const holdout = result.holdout;

  const metrics = add(panel, 'div', '', 'metrics reveal');
  addMetric(metrics, 'Before repair', before.rows + ' / ' + before.expected + ' orders');
  addMetric(metrics, 'After repair', after.rows + ' / ' + after.expected + ' orders');
  addMetric(metrics, 'Second batch', holdout.rows + ' / ' + holdout.expected + ' orders');
  addMetric(metrics, 'After total', formatAmount(after.total_paise));

  add(panel, 'p', before.rows + ' of ' + before.expected + ' orders imported before repair. ' +
      before.mismatches + ' imported amounts disagree with the ledger.', 'reveal');
  if (before.missing.length) add(panel, 'p', 'Missing IDs include ' + before.missing.join(', '), 'reveal');

  add(panel, 'h3', 'Proposed rule change');
  add(panel, 'pre', result.diff.join('\n→ '), 'reveal');

  add(panel, 'h3', 'Independent verification');
  const table = add(add(panel, 'div', '', 'scroll reveal'), 'table', '');
  const head = table.createTHead().insertRow();
  for (const name of ['Check', 'Before', 'After', 'Second batch']) add(head, 'th', name).scope = 'col';
  const body = table.createTBody();
  for (const check of Object.keys(before.checks)) {
    const row = body.insertRow();
    add(row, 'th', check).scope = 'row';
    for (const run of [before, after, holdout]) {
      const ok = Boolean(run.checks[check]);
      add(row, 'td', ok ? 'Pass' : 'Fail', ok ? 'pass' : 'fail');
    }
  }

  const sample = [result.evidence.headers, ...result.evidence.sample].join('\n');
  const preview = add(panel, 'details', '', 'reveal');
  add(preview, 'summary', 'Preview source CSV rows & supplier contract');
  add(preview, 'pre', sample);
  add(preview, 'pre', JSON.stringify(result.evidence.contract, null, 2));

  const evidence = add(panel, 'details', '', 'reveal');
  add(evidence, 'summary', 'Inspect source evidence');
  add(evidence, 'pre', JSON.stringify(result.evidence, null, 2));

  add(panel, 'small', 'Server runtime ' + result.duration_ms + ' ms' +
    (result.usage?.totalTokenCount ? ' · ' + result.usage.totalTokenCount + ' tokens' : ''), 'meta reveal');
}

el('setup').addEventListener('input', resetReport);
el('setup').addEventListener('submit', async event => {
  event.preventDefault();
  const payload = {case: el('incident').value, seed: Number(el('seed').value), mode: el('mode').value};
  const controls = Array.from(el('setup').elements);
  controls.forEach(input => input.disabled = true);
  el('details').replaceChildren();
  setStatus('Checking the import and replaying the proposed rule…', 'checking');
  try {
    const response = await fetch('/api/run', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw Error(result.error || 'Diagnosis unavailable.');
    render(result);
  } catch (err) {
    setStatus(err.message || 'Diagnosis unavailable.', 'error');
  } finally {
    controls.forEach(input => input.disabled = false);
    el('report').focus();
  }
});

init().catch(() => { setStatus('Incident list unavailable. Reload to retry.', 'error'); });
