# Testing & Benchmark Verification

## Running the Test Suite

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Test Coverage Map

- `tests/test_agent.py` (11 tests): Natural-language parsing, unknown tool rejection, invalid args, out-of-order tool recovery, unsupported verification claim rejection, live multi-turn replanning, turn limit enforcement, primary-to-fallback model switching, deterministic fallback when all models fail, wall-clock timeout recovery, prompt-injection isolation, `GeminiToolClient` safety settings/timeout contract, demo mode without API key, TTL cache eviction/expiry, and executable `regression.py` export verification.
- `tests/test_http.py` (7 tests): Static asset routes & `404` on removed legacy routes, `/api/scenarios`, `/api/triage` (demo, validation, payload limits, `405` method rejection, `503` before `429`, rate limiting & cache), `/api/investigate`, origin rejection, security headers + accessibility markup checks (`lang`, `#main`, `#liveStatus`, unique IDs), and optional Basic auth.
- `tests/test_operations.py` (6 tests): CSV/XLSX parity, malformed CSV/size bounds, demo outcomes, planner recovery, conflicting references, and mixed date/currency detection.
- `tests/browser_smoke.py`: Optional Playwright Chromium smoke checks at `390px` and `1280px` viewports.

## Running the Benchmark & Live Smoke Checks

```powershell
.\.venv\Scripts\python.exe benchmark.py
.\.venv\Scripts\python.exe scripts/smoke.py http://127.0.0.1:8000
```

`benchmark.py` compares deterministic baseline, scripted AI-assisted tool orchestration, and failure/fallback recovery across the 4 triage scenarios plus 400 reconciliation fixtures. `scripts/smoke.py` verifies 13 live HTTP, header, and abuse-guard checks.
