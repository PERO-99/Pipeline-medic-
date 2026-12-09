# Testing & Benchmark Verification

## Running All Automated Checks

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m coverage run -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m coverage report
node --check static/console.js
node --test tests/frontend.test.mjs
.\.venv\Scripts\python.exe -m pip_audit -r requirements.txt
```

### Test Coverage Map

- `tests/test_agent.py` (13 tests): Natural-language parsing & inline CSV extraction, HTTP `422` off-domain rejection, unknown tool rejection, invalid args, out-of-order recovery, unsupported verification claim rejection, live multi-turn replanning, turn/timeout limits, primary-to-fallback model switching, deterministic fallback, prompt-injection isolation, currency/date/unit `REJECTED`/`NEEDS EVIDENCE` enforcement, `GeminiToolClient` safety settings/model validation, TTL cache eviction/expiry, and subprocess execution of exported `regression.py` (`VERIFIED`, `PARTIALLY VERIFIED`, and `REJECTED`).
- `tests/test_http.py` (9 tests): Static assets (`/favicon.svg`) & `404` on legacy paths, Vercel rewrite routing (`/api/index?__path=...`), `/api/scenarios`, `/api/triage` (demo, `422`, `405` with CSP, `401` with security headers, `503` before `429`, spoofed `X-Forwarded-For` immunity locally, `Retry-After` & `X-RateLimit-Remaining`), `/api/investigate` live multi-turn agent, currency-mismatch rejection, & honest `fallback` preservation, gzip compression, and HTML/CSS accessibility checks.
- `tests/test_operations.py` (11 tests): CSV/XLSX parity, malformed CSV/size bounds, demo outcomes, planner recovery, currency/unit/date normalization & ambiguity rejection, audit cases A–D (`USD` vs `INR`, date mismatch, missing currency, `amount_paise` vs `amount`), timestamps/timezones, semantic date isolation, unconfirmed header mapping suggestions, conflicting duplicate IDs, holdout currency/date traps, and 14-check evaluation reports.
- `tests/frontend.test.mjs` (4 tests): Node unit tests for CSV formula-injection escaping (`=`, `+`, `-`, `@`, `\t`, `\r`), filename sanitization, honest `sourceLabel`, and HTML/CSS focus-visible & reduced-motion contracts.
- `tests/browser_smoke.py`: Playwright Chromium smoke checks at `390px` and `1280px` viewports (runs in CI via `.github/workflows/check.yml`).

## Running the Benchmark & Live Smoke Checks

```powershell
.\.venv\Scripts\python.exe benchmark.py
.\.venv\Scripts\python.exe scripts/smoke.py https://pipeline-medic-five.vercel.app
```

`benchmark.py` evaluates deterministic baseline, scripted AI-assisted tool orchestration, failure/fallback recovery, and off-domain `422` rejection across the 4 triage scenarios plus 400 reconciliation fixtures. `scripts/smoke.py` verifies 16 live HTTP, header, and abuse-guard checks.
