# Testing & Benchmark Verification

## Running the Test Suite

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Test Coverage Map

- `tests/test_agent.py`: Natural-language parsing, unknown tool rejection, invalid args, out-of-order tool recovery, unsupported verification claim rejection, live multi-turn replanning, turn limit enforcement, primary-to-fallback model switching, deterministic fallback when all models fail, wall-clock timeout recovery, prompt-injection isolation, demo mode without API key, and TTL cache eviction/expiry.
- `tests/test_http.py`: Static asset routes, `/api/scenarios`, `/api/triage` (demo, validation, payload limits, rate limiting, missing key 503), `/api/investigate`, `/api/search`, `/api/run`, origin rejection, and optional Basic auth.
- `tests/test_operations.py`: CSV/XLSX parity, malformed CSV/size bounds, demo outcomes, planner recovery, conflicting references, and mixed date/currency detection.
- `tests/test_lab.py`: Rule validation, 60-seed composed rule counterexamples, witness minimization, CSV parsing, and executing generated `regression.py` tests in subprocesses.
- `tests/test_medic.py`: 400 seeded incident scenarios, duplicate/swapped-value traps, and mocked Gemini provider contract.
- `tests/browser_smoke.py`: Optional Playwright Chromium smoke checks at `390px` and `1280px` viewports.

## Running the Benchmark

```powershell
.\.venv\Scripts\python.exe benchmark.py
```

Compares deterministic baseline, scripted AI-assisted tool orchestration, and failure/fallback recovery across the 4 triage scenarios plus 400 reconciliation fixtures and 400 classic import cases.
