# ∿ LedgerGuard

> **Describe a broken sales or settlement import in plain words, paste CSV rows inline, or launch a built-in scenario in one click. A bounded Google Gemini agent plans repairs on isolated copies, normalizes amounts and dates without discarding currency/unit semantics, verifies 14 financial & schema invariants plus a separate holdout batch, and exports an audited CSV and executable `regression.py` test.**

[![Verify LedgerGuard](https://github.com/PERO-99/Pipeline-medic-/actions/workflows/check.yml/badge.svg)](https://github.com/PERO-99/Pipeline-medic-/actions/workflows/check.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Tests](https://img.shields.io/badge/tests-38%20Py%20%2B%205%20JS-brightgreen)
![Coverage](https://img.shields.io/badge/branch%20coverage-93%25-brightgreen)
![Smoke](https://img.shields.io/badge/smoke%20checks-16%2F16-brightgreen)
![Gemini](https://img.shields.io/badge/Google-Gemini%20Tool%20Calling-4285F4)
[![Vercel Live](https://img.shields.io/badge/Vercel-Live%20Demo-000000?logo=vercel)](https://pipeline-medic-five.vercel.app/)
![License](https://img.shields.io/badge/License-MIT-blue)

**Live Demo:** **https://pipeline-medic-five.vercel.app/** · **Category:** PromptWars · Autonomous Systems Track

### Try the One-Click Demo Immediately

1. Open **https://pipeline-medic-five.vercel.app/** (no login, upload, or API key required).
2. Keep **Demo mode** and **Settlement drift** selected and click **Run sample repair**.
3. Review the verification summary (`4 duplicate rows removed, 1 ID corrected`, `13/13 applicable checks passed · 1 not applicable`), click **Approve export**, then download the repaired CSV or click **Download regression test for this repository** (`regression.py`). To run the downloaded test, place `regression.py` in the repository root (it imports `operations.py`) and run `python regression.py`.

---

## At a Glance

| Dimension | Implementation |
|---|---|
| **Problem** | Broken sales/settlement CSV & XLSX imports silently duplicate webhook retries, inject currency/date drift, or misalign ledger totals—and unguarded AI edits risk corrupting production books. |
| **Solution** | An autonomous triage agent that parses natural-language goals or inline/uploaded CSV & XLSX batches, rejects unrelated off-domain prompts (`422`), simulates allowlisted copy repairs, and verifies totals against an independent ledger + holdout batch. |
| **AI vs. Code Boundary** | Gemini selects allowlisted tools (`inspect_and_profile`, `simulate_repair`, `verify_holdout`, `submit_report`), adapts on errors, and summarizes evidence. Deterministic Python code (`agent.py`, `operations.py`) executes edits on copies, runs decimal ledger math, and assigns the release verdict. |
| **Reliability** | Bounded 6-turn loop, 12s per-call timeout, 40s request budget, automatic fallback model (`gemini-flash-lite-latest`), safety filters (`BLOCK_MEDIUM_AND_ABOVE`), deterministic recovery planner, and TTL caching for verified AI runs. |
| **Security** | Server-side `GEMINI_API_KEY`, `<untrusted_request>` delimiter isolation, unsupported-claim guard in `submit_report`, strict CSP & `DENY`/`nosniff`/`COOP` headers across success and `401`/`405`/`422`/`429` error responses, `Sec-Fetch-Site` + `Origin` checks, proxy-gated rate limiting (`Retry-After`, `X-RateLimit-Remaining`), and CSV formula escaping. |
| **Evidence** | **38/38** Python unit/HTTP/agent tests (**93%** branch coverage) · **5/5** Node frontend tests · **16/16** smoke checks verified on live Vercel deployment · **28/28** adversarial currency/unit/date/holdout traps (`0.0` false acceptance) · **400/400** reconciliation fixtures · `ruff` & `mypy` clean. |

---

## Product Screenshots

| Zero-Setup Landing & Scenario Picker | Verified Reconciliation (Demo Mode) |
|---|---|
| ![Zero-Setup Landing](docs/screenshots/01-first-screen-demo.jpg) | ![Verified Reconciliation Demo](docs/screenshots/02-verified-reconciliation-demo.jpg) |
| *One-click **Settlement drift** demo, **AI agent** mode toggle, and optional CSV/XLSX attachment without mandatory setup.* | *Shows `4 duplicate rows removed, 1 ID corrected`, `13/13` applicable checks passed (`1` not applicable), cumulative ledger chart, and holdout verification.* |

| Live Google Gemini Agent Mode | Methodology & Safety Invariants |
|---|---|
| ![Live Gemini Agent Mode](docs/screenshots/03-ai-agent-gemini-mode.jpg) | ![Methodology and Safety](docs/screenshots/04-methodology-safety.jpg) |
| *Natural-language triage planned by Gemini tool calling (`PLANNED BY GEMINI AGENT`) with bounded 6-turn execution and deterministic verification.* | *Bounded autonomous loop, unsupported-claim guard, upload hardening, transport security headers, and reproducible benchmark.* |

---

## How the Autonomous Workflow Operates

1. **Understand (`agent.parse_goal`)**: Validates length (`3–600` chars), extracts inline CSV tables if pasted directly into the prompt, rejects unrelated non-pipeline prompts honestly with **HTTP `422`** (`GoalRejectedError`), and wraps untrusted user text inside `<untrusted_request>` tags.
2. **Plan & Select (`agent.run_triage`)**: Both text scenarios and custom CSV/XLSX uploads (`/api/investigate`) in **AI agent** mode execute the bounded Gemini `generateContent` tool loop (`<= 6` turns, `12s` per-call timeout) with automatic model fallback and deterministic recovery.
3. **Inspect (`inspect_and_profile`)**: Profiles columns, missing cells, duplicate rows, whitespace identifiers, formatted currency strings (`"$1,250.00"`), mixed dates (`20/12/2026` vs `2026-12-21`), and initial 6 ledger checks.
4. **Simulate & Adapt (`simulate_repair`)**: Applies only allowlisted copy repairs—`"Trim identifier"`, `"Normalize amounts"`, `"Standardize ISO dates"`, `"Remove exact duplicates"`—on an isolated copy and returns structured check feedback so the agent adapts cleanly.
5. **Verify (`verify_holdout`)**: Runs all **14 primary & separate-holdout invariants** (IDs, Decimal amounts, currency consistency, amount-unit consistency, date validity, per-transaction date reconciliation, required fields, schema contract, duplicate conflicts, holdout parity). Sets the authoritative verdict (`VERIFIED`, `PARTIALLY VERIFIED`, `REJECTED`, or `NEEDS EVIDENCE`).
6. **Deliver (`submit_report`)**: Blocks false `"VERIFIED"` wording if verification failed, unlocks in-place export approval for **Download repaired CSV**, and generates a repository **`regression.py`** test (which imports `operations.py`) across both triage and upload runs.

```mermaid
flowchart LR
    U[Browser UI<br/>Single-Page Workspace] -- POST /api/triage or /api/investigate --> H
    H[server.py / api/index.py<br/>CSP · COOP · Gzip · Rate Limit · 422 Guard] -- Demo / Fallback --> D[Deterministic Planner]
    H -- Live AI --> A[Bounded Agent Loop<br/>≤ 6 turns · 12s timeout · Model Fallback]
    A <-- functionDeclarations (4 tools) --> G[(Gemini API<br/>gemini-3.5-flash-lite)]
    A --> T[Allowlisted TOOL_HANDLERS<br/>inspect · simulate · verify · submit]
    D --> T
    T --> S[(Authoritative AgentState<br/>operations.py Decimal & Format Verifier)]
    S --> U
```

---

## Built-In Scenarios (Zero Upload Required)

| Scenario | Simulated Incident | Expected Outcome |
|---|---|---|
| **Settlement drift** | Trailing spaces on order IDs + 4 duplicate rows | `VERIFIED` — `Trim identifier -> Remove exact duplicates`, passes 13/13 applicable checks + separate holdout |
| **Duplicate orders** | 4 exact duplicate rows from webhook retries | `VERIFIED` — `Remove exact duplicates`, preserves every unique order and total |
| **Amount mismatch** | Order amount disagrees with bank settlement ledger | `REJECTED` — honestly blocks export and preserves original input |
| **Mixed dates & currency** | Currency symbols (`$`), mixed dates (`02/12/2026` vs `2026-12-*`), duplicates, and missing ledger | `NEEDS EVIDENCE` — safely cleans whitespace, amounts, dates, and duplicates while requesting a reference ledger |

---

## Quick Start

### 1. Run Locally (Demo Mode Works With Zero API Key)

Requires **Python 3.12+** (plus **Node.js 22+** to run frontend unit tests):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe server.py
```

Open **http://127.0.0.1:8000**.

### 2. Enable Live Gemini AI Mode

Set `GEMINI_API_KEY` as a server-side environment variable before starting the server (see `.env.example`):

```powershell
$env:GEMINI_API_KEY = Read-Host -MaskInput "Gemini API key"
.\.venv\Scripts\python.exe server.py
```

Default models: `GEMINI_MODEL=gemini-3.5-flash-lite` and `GEMINI_FALLBACK_MODEL=gemini-flash-lite-latest`.

### 3. Deploy on Vercel

Configured via [`vercel.json`](vercel.json) and [`api/index.py`](api/index.py):

1. Push to GitHub (`PERO-99/Pipeline-medic-`).
2. Import the repository in **Vercel** (`Python` or `Other` preset).
3. Add `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash-lite`, and `GEMINI_FALLBACK_MODEL=gemini-flash-lite-latest` under **Settings -> Environment Variables** (`Production and Preview`).
4. Deploy and verify the live smoke suite against [`https://pipeline-medic-five.vercel.app`](https://pipeline-medic-five.vercel.app/):

```powershell
.\.venv\Scripts\python.exe scripts/smoke.py https://pipeline-medic-five.vercel.app
```

---

## Measured Benchmarks & Tests

Reproduce all automated checks locally:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m coverage run -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m coverage report
node --test tests/frontend.test.mjs
.\.venv\Scripts\python.exe -m pip_audit -r requirements.txt
.\.venv\Scripts\python.exe benchmark.py
.\.venv\Scripts\python.exe scripts/smoke.py https://pipeline-medic-five.vercel.app
```

### Latest Measured Results ([`benchmark-results.json`](benchmark-results.json))

| Suite / Mode | Measured Result |
|---|---|
| **Python Unit, HTTP & Agent Tests** | **33 / 33 passing** (`88%` branch coverage; `provider.py` `100%`, `agent.py` `91%`, `operations.py` `87%`) |
| **Frontend JS Unit & a11y Tests** | **4 / 4 passing** via `node --test tests/frontend.test.mjs` |
| **Static & Supply-Chain Checks** | `ruff check .` clean · `node --check static/console.js` clean · `pip-audit` `0` vulnerabilities |
| **Live Deployment Smoke (`https://pipeline-medic-five.vercel.app`)** | **16 / 16 passing** (`/healthz`, `/favicon.svg`, strict CSP, `XFO`, `nosniff`, `COOP`, `422`/`403`/`415`/`400`/`413`/`405`) + Live Gemini `200 VERIFIED` in `3,721.08 ms` (`2,675` tokens) |
| **Adversarial Suite (20 traps)** | **20 / 20 matched** (`1.0` accuracy, `0.0` false acceptance, `0.0` false rejection, `1.0` holdout detection across USD/INR, paise/major, invalid/ambiguous dates) |
| **Reconciliation Fixtures (400 cases)** | **100 / 100** verified repairs · **0** false accepts · **0** false rejects · `1.489 ms` mean |
| **Triage: `baseline_deterministic`** | Completion `1.0` · Verified accuracy `1.0` · Off-domain rejected `1.0` · `5` mean tool calls · `3.048 ms` |
| **Triage: `ai_assisted_scripted`** | Completion `1.0` · Verified accuracy `1.0` · Off-domain rejected `1.0` · `896` synthetic stub tokens (`2,675–4,438` tokens in live Gemini runs) |
| **Triage: `failure_fallback`** | Completion `1.0` · Verified accuracy `1.0` · Off-domain rejected `1.0` · Recovery rate `1.0` · `2.955 ms` |

---

## Repository Structure

```text
├── agent.py                  # Bounded multi-turn agent, TOOL_HANDLERS, 422 guard, inline CSV & TTL cache
├── operations.py             # Bounded CSV/XLSX ingest, currency/date/trim/dedupe repairs & holdout checks
├── provider.py               # GeminiToolClient (function calling + safety settings)
├── server.py                 # HTTP server with CSP across 401/405, gzip, Sec-Fetch-Site & rate limiting
├── benchmark.py              # Reproducible benchmark across 400 fixtures and 3 triage modes
├── pyproject.toml            # Ruff, mypy, and coverage configuration
├── SECURITY.md               # Threat model table mapping controls to automated tests
├── api/index.py              # Vercel Python serverless entrypoint
├── vercel.json               # Vercel routing, bundle exclusions & strict edge headers
├── static/
│   ├── index.html            # Single-page LedgerGuard UI (Triage agent + Methodology + #liveStatus)
│   ├── console.css           # Indigo/Cyan dark & Sapphire light themes, focus-visible & reduced-motion
│   └── console.js            # In-place approval state, SVG chart, CSV/regression export & audit log
├── scripts/smoke.py          # 16-check HTTP & security smoke verifier
├── tests/                    # 33 Python tests, 4 Node.js tests & Playwright browser smoke script
├── docs/                     # Architecture, OpenAPI 3.1 schema, security, testing & originality docs
├── LICENSE                   # MIT License
└── THIRD_PARTY_NOTICES.md    # Dependency notices & architectural study acknowledgement
```

---

## Documentation, Attribution & Known Limitations

- **Docs**: [`SECURITY.md`](SECURITY.md) · [`docs/openapi.yaml`](docs/openapi.yaml) · [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/SECURITY.md`](docs/SECURITY.md) · [`docs/TESTING.md`](docs/TESTING.md) · [`docs/ORIGINAL_CONTRIBUTIONS.md`](docs/ORIGINAL_CONTRIBUTIONS.md)
- **Originality & Attribution**: All Python backend modules, tool contracts, tests, and vanilla frontend workspaces were implemented independently for the data-pipeline triage domain. EcoPilot (`https://github.com/chinmaymeshram1-wq/promptwar`, MIT) was studied strictly as an architectural reference; zero EcoPilot source code was copied. See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and [`LICENSE`](LICENSE).
- **Known Limitations**:
  - In-memory `TtlCache`, rate limiter (`6`/min/client, `30`/min global), and session audit log do not persist across serverless cold starts or process restarts.
  - `mypy` compiled extensions (`mypyc`) are blocked by local Windows Application Control policy here, while full `mypy` type-checking and Playwright browser checks (`tests/browser_smoke.py`) run in CI ([`.github/workflows/check.yml`](.github/workflows/check.yml)).
