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
  assert.match(css, /\.segment:has\(input:focus-visible\)/);
  assert.match(css, /prefers-reduced-motion:reduce/);
});
