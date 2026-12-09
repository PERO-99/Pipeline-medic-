import assert from 'node:assert/strict';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import test from 'node:test';

const require = createRequire(import.meta.url);
const ui = require('../static/console.js');

test('escapeCsvCell neutralizes spreadsheet formula payloads while keeping numbers intact', () => {
  assert.equal(ui.escapeCsvCell('=CMD("calc")'), '"\'=CMD(""calc"")"');
  assert.equal(ui.escapeCsvCell('+SUM(A1:A2)'), '"\'+SUM(A1:A2)"');
  assert.equal(ui.escapeCsvCell('-1+1'), '"\'-1+1"');
  assert.equal(ui.escapeCsvCell('@IMPORT'), '"\'@IMPORT"');
  assert.equal(ui.escapeCsvCell('\t=2+2'), '"\'\t=2+2"');
  assert.equal(ui.escapeCsvCell(' -5'), '"\' -5"');
  assert.equal(ui.escapeCsvCell('-42.50'), '"-42.50"');
  assert.equal(ui.escapeCsvCell('1250'), '"1250"');
});

test('rowsToCsv and exportCsvFilename format clean CRLF CSV files', () => {
  const csv = ui.rowsToCsv([{ order_id: 'TX-1', amount: '=99' }]);
  assert.equal(csv, '"order_id","amount"\r\n"TX-1","\'=99"');
  assert.equal(ui.exportCsvFilename('bank export (1).xlsx', 'upload'), 'bank-export--1--repaired.csv');
  assert.equal(ui.exportCsvFilename('', 'mixed'), 'mixed-repaired.csv');
});

test('sourceLabel and statusClass reflect real backend execution states accurately', () => {
  assert.equal(ui.sourceLabel({ source: 'gemini', cached: false }), 'Planned by Gemini agent');
  assert.equal(ui.sourceLabel({ source: 'gemini', cached: true }), 'Gemini agent · cached');
  assert.equal(ui.sourceLabel({ source: 'fallback' }), 'Deterministic fallback');
  assert.equal(ui.sourceLabel({ source: 'demo' }), 'Demo · deterministic');
  assert.equal(ui.statusClass('VERIFIED'), 'badge ok');
  assert.equal(ui.statusClass('REJECTED'), 'badge bad');
  assert.equal(ui.statusClass('NEEDS EVIDENCE'), 'badge warn');
});

test('HTML and CSS uphold keyboard focus and semantic landmarks', () => {
  const html = fs.readFileSync(new URL('../static/index.html', import.meta.url), 'utf8');
  const css = fs.readFileSync(new URL('../static/console.css', import.meta.url), 'utf8');
  assert.match(html, /<meta name="description"/);
  assert.match(html, /id="liveStatus"[^>]*aria-live="polite"/);
  assert.match(html, /id="themeBtn"[^>]*aria-pressed="false"/);
  assert.match(html, /<h1[^>]*id="triageHeading"[^>]*>Fix a broken sales import<\/h1>/);
  assert.equal((html.match(/<h1\b/g) || []).length, 1);
  assert.match(html, /<h2[^>]*id="methodHeading"[^>]*>Methodology<\/h2>/);
  assert.match(html, /<button[^>]*id="runBtn"[^>]*>Run sample repair<\/button>/);
  assert.match(html, /Four duplicate rows and an order ID with trailing whitespace\. Can the batch be reconciled\?/);
  assert.doesNotMatch(html, /6\/6 \+ holdout/);
  assert.doesNotMatch(html, /Run Settlement drift demo/);
  assert.match(css, /\.segment:has\(input:focus-visible\)/);
  assert.match(css, /prefers-reduced-motion:reduce/);
});

test('summarizeCheckCounts, summarizeOutcome, and summarizeTrace reflect N/A checks and execution evidence', () => {
  const checksDetail = Array.from({ length: 13 }, (_, idx) => ({
    name: `Check ${idx + 1}`,
    status: 'PASS',
    passed: true
  })).concat([{ name: 'Per-transaction date reconciliation', status: 'NOT_APPLICABLE', passed: false }]);

  const counts = ui.summarizeCheckCounts({ checks_detail: checksDetail });
  assert.equal(counts.passed, 13);
  assert.equal(counts.applicable, 13);
  assert.equal(counts.notApplicable, 1);
  assert.equal(counts.kpiText, '13 / 13');
  assert.equal(counts.headerText, '13/13 applicable checks passed · 1 not applicable');

  const verified = ui.summarizeOutcome({
    status: 'VERIFIED',
    holdout: true,
    changes: [
      { action: 'Remove exact duplicates', after: '' },
      { action: 'Remove exact duplicates', after: '' },
      { action: 'Remove exact duplicates', after: '' },
      { action: 'Remove exact duplicates', after: '' },
      { action: 'Trim identifier whitespace', after: 'TX-001' }
    ]
  });
  assert.equal(verified.headline, '4 duplicate rows removed, 1 ID corrected');
  assert.equal(verified.detail, 'Repaired totals match the reference ledger. Separate holdout passed.');

  const rejected = ui.summarizeOutcome({
    status: 'REJECTED',
    checks_detail: [{
      name: 'Per-transaction amount reconciliation',
      status: 'FAIL',
      blocking: true,
      affected_ids: ['TX-4103'],
      failure_reason: "Amount mismatch on ['TX-4103']"
    }]
  });
  assert.equal(rejected.headline, 'Export blocked: amount mismatch on TX-4103.');
  assert.match(rejected.detail, /Export blocked: Amount mismatch on \['TX-4103'\]/);

  const rejectedCurrency = ui.summarizeOutcome({
    status: 'REJECTED',
    checks_detail: [{
      name: 'Currency consistency',
      status: 'FAIL',
      blocking: true,
      affected_ids: ['TX-9001'],
      failure_reason: 'Conflicting currency USD vs INR'
    }]
  });
  assert.equal(rejectedCurrency.headline, 'Export blocked: currency mismatch on TX-9001.');

  const rejectedNoId = ui.summarizeOutcome({
    status: 'REJECTED',
    checks_detail: [{
      name: 'Total reconciliation',
      status: 'FAIL',
      blocking: true,
      affected_ids: [],
      failure_reason: 'Aggregate batch total disagrees with reference.'
    }]
  });
  assert.equal(rejectedNoId.headline, 'Export blocked: total reconciliation failed.');

  const needsEvidence = ui.summarizeOutcome({
    status: 'NEEDS EVIDENCE',
    checks_detail: [{ status: 'NEEDS_EVIDENCE', failure_reason: 'Currency is missing' }]
  });
  assert.match(needsEvidence.detail, /Missing or ambiguous evidence: Currency is missing/);

  const traceSummary = ui.summarizeTrace({
    source: 'gemini',
    status: 'VERIFIED',
    holdout: true,
    trace: [
      { tool: 'inspect_and_profile', ok: true },
      { tool: 'simulate_repair', ok: false },
      { tool: 'simulate_repair', ok: true },
      { tool: 'verify_holdout', ok: true }
    ]
  });
  assert.equal(traceSummary.sourceText, 'Planned by Gemini agent');
  assert.equal(traceSummary.flowText, 'Inspected batch → Attempted repair → Failed check → Revised repair → Holdout passed');
});
