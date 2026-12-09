'use strict';
const field = id => document.getElementById(id);
const presets = [
  [[{dedupe:['order_id']}], [{dedupe:['customer', 'amount']}], 'ids'],
  [[], [{require:'channel'}], 'ids'],
  [[], [{round_amount:100}], 'amounts'],
  [[{dedupe:['order_id']}], [], 'repeat']
];
const sampleCsv = 'order_id,customer,amount,channel\nO1,Ada,250,web\nO2,Ada,250,store\nO3,Ravi,500,';

function setStatus(text, state) {
  const status = field('status');
  status.textContent = text;
  if (state) status.dataset.state = state;
  else delete status.dataset.state;
}

function syncChips() {
  const idx = String(field('preset').selectedIndex);
  document.querySelectorAll('.chip[data-preset]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.preset === idx);
  });
}

function loadPreset(indexOverride) {
  if (typeof indexOverride === 'number') field('preset').selectedIndex = indexOverride;
  const [base, change, check] = presets[field('preset').selectedIndex];
  field('base').value = JSON.stringify(base);
  field('candidate').value = JSON.stringify(change);
  field('contract').value = check;
  field('results').replaceChildren();
  setStatus('Ready to compare the two rules.');
  syncChips();
}

function node(parent, tag, text, cls) {
  const child = document.createElement(tag);
  child.textContent = text;
  if (cls) child.className = cls;
  parent.append(child);
  return child;
}

function parseRule(id, label) {
  try {
    return JSON.parse(field(id).value);
  } catch {
    throw new Error(label + ' must be valid JSON.');
  }
}

function showRows(parent, title, rows) {
  const wrap = node(parent, 'div', '', 'reveal');
  node(wrap, 'h3', title);
  if (!rows.length) { node(wrap, 'p', 'No rows survived.'); return; }
  const table = node(node(wrap, 'div', '', 'scroll'), 'table', '');
  const columns = ['order_id', 'customer', 'amount', 'channel'];
  const head = table.createTHead().insertRow();
  for (const col of columns) node(head, 'th', col).scope = 'col';
  const body = table.createTBody();
  for (const item of rows) {
    const row = body.insertRow();
    for (const col of columns) node(row, 'td', String(item[col] === '' ? '(empty)' : item[col]));
  }
}

function download(parent, name, data) {
  const button = node(parent, 'button', 'Download ' + name);
  button.type = 'button';
  button.onclick = () => {
    const url = URL.createObjectURL(new Blob([data], {type:'text/plain'}));
    const link = node(parent, 'a', '');
    link.href = url; link.download = name; link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
}

function copyBtn(parent, label, data) {
  const button = node(parent, 'button', label, 'secondary');
  button.type = 'button';
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(data);
      const old = button.textContent;
      button.textContent = 'Copied!';
      setTimeout(() => { button.textContent = old; }, 1400);
    } catch {
      setStatus('Clipboard unavailable. Use the Download button instead.', 'error');
    }
  };
}

function report(result, request) {
  const root = field('results');
  setStatus(
    result.found ? 'Counterexample found. The baseline satisfies the requirement and the candidate fails.' :
      'No regression found within the 128-batch search budget.',
    result.found ? 'found' : 'clean'
  );
  const stats = node(root, 'div', '', 'statsbar reveal');
  node(stats, 'span', result.attempts + ' batches tried', 'statpill');
  node(stats, 'span', result.skipped + ' excluded for failing baseline', 'statpill');
  node(stats, 'span', result.search_ms + ' ms search time', 'statpill');
  node(stats, 'span', result.mode === 'live' ? 'Gemini suggestion + seeded search' : 'Seeded search', 'statpill');
  if (!result.found) return;
  showRows(root, result.source + ' input · reduced from ' + result.original + ' to ' + result.rows.length + ' rows', result.rows);
  if (request.contract === 'repeat') showRows(root, 'Candidate after a single import', result.single);
  const suffix = request.contract === 'repeat' ? ' after importing the batch twice' : '';
  showRows(root, 'Baseline output' + suffix, result.baseline);
  showRows(root, 'Candidate output' + suffix, result.candidate);
  const exports = node(root, 'div', '', 'reveal');
  node(exports, 'p', 'Place both downloads beside lab.py. Run python regression.py, then edit candidate.json and rerun to check the fix.');
  download(exports, 'regression.py', result.test);
  download(exports, 'candidate.json', JSON.stringify(request.candidate, null, 2));
  copyBtn(exports, 'Copy regression.py', result.test);
}

loadPreset();
field('preset').onchange = () => loadPreset();
document.querySelectorAll('.chip[data-preset]').forEach(btn => {
  btn.onclick = () => loadPreset(Number(btn.dataset.preset));
});
field('loadSampleCsv').onclick = () => {
  field('csv').value = sampleCsv;
  field('results').replaceChildren();
  setStatus('Sample CSV loaded. Click Find a counterexample to test it first.');
};
field('clearCsv').onclick = () => {
  field('csv').value = '';
  field('results').replaceChildren();
  setStatus('Ready to compare the two rules.');
};
field('lab').oninput = () => {
  field('results').replaceChildren();
  setStatus('Ready to compare the two rules.');
};
field('lab').onsubmit = async e => {
  e.preventDefault();
  field('results').replaceChildren();
  const controls = Array.from(field('lab').elements);
  try {
    const request = {
      csv: field('csv').value.trim(),
      base: parseRule('base', 'Baseline rule'),
      candidate: parseRule('candidate', 'Candidate rule'),
      contract: field('contract').value,
      mode: field('mode').value,
      seed: Number(field('seed').value)
    };
    controls.forEach(c => c.disabled = true);
    setStatus('Searching and replaying candidate batches…', 'searching');
    const response = await fetch('/api/search', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(request)});
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || 'Search unavailable.');
    report(result, request);
  } catch (error) {
    setStatus(error.message || 'Search unavailable.', 'error');
  } finally {
    controls.forEach(c => c.disabled = false);
    field('finding').focus();
  }
};
