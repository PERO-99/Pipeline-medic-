# ∿ LedgerGuard · Pipeline Medic 2.0

> **Describe a broken sales or settlement import in plain words—or launch a built-in scenario in one click. A bounded Google Gemini agent plans repairs, simulates them on an isolated copy, verifies 6 ledger invariants plus a disjoint holdout batch, and exports an audited CSV and `regression.py` test.**

[![Verify LedgerGuard](https://github.com/PERO-99/Pipeline-medic-/actions/workflows/check.yml/badge.svg)](https://github.com/PERO-99/Pipeline-medic-/actions/workflows/check.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Tests](https://img.shields.io/badge/tests-39%20passing-brightgreen)
![Smoke](https://img.shields.io/badge/smoke%20checks-11%2F11%20passing-brightgreen)
![Gemini](https://img.shields.io/badge/Google-Gemini%20Tool%20Calling-4285F4)
![Vercel](https://img.shields.io/badge/Vercel-Ready-000000?logo=vercel)
![Docker](https://img.shields.io/badge/Docker-Non--Root-2496ED?logo=docker&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-blue)

**Category:** PromptWars · Autonomous Systems Track · **Zero mandatory upload, zero login, and zero API key required in Demo mode.**

---

## At a Glance

| Dimension | Implementation |
|---|---|
| **Problem** | Broken sales/settlement CSV & XLSX imports silently drop orders, duplicate webhook retries, or misalign totals—and blind AI fixes risk corrupting production financial ledgers. |
| **Solution** | An autonomous triage agent that understands natural-language symptoms, profiles schemas, simulates allowlisted repairs on an isolated copy, and verifies totals against an independent settlement ledger + holdout batch. |
| **AI vs. Code Boundary** | Gemini plans tool calls, adapts on errors, and summarizes outcomes. Deterministic Python code (`agent.py`, `operations.py`) executes edits on copies, computes decimal totals, and locks the final release verdict. |
| **Reliability** | Bounded 6-turn loop, 12s per-call timeout, 40s request budget, automatic fallback model (`gemini-flash-lite-latest`), deterministic recovery planner, and TTL caching for verified AI runs. |
| **Security** | Server-side `GEMINI_API_KEY`, `<untrusted_request>` prompt-injection isolation, unsupported-claim guard in `submit_report`, strict CSP, `X-Frame-Options: DENY`, same-origin `POST` check, rate limiting, and CSV formula-injection escaping. |
| **Evidence** | **39/39** Python unit/HTTP/agent tests · **11/11** live deployment smoke checks · **400/400** reconciliation fixtures (`0` false accepts, `0` false rejects) · **400/400** classic import diagnostics. |

---

## How the Autonomous Workflow Operates

1. **Understand (`agent.parse_goal`)**: Validates length (`3–600` chars), escapes `<untrusted_request>` delimiters, flags prompt-injection patterns (`Input guard`), and resolves the target pipeline context.
2. **Plan & Select (`agent.run_triage`)**: In **AI agent** mode, invokes Gemini `generateContent` with `functionDeclarations` (`<= 6` turns, `12s` per-call timeout). In **Demo mode** or on provider outage, runs the deterministic planner through the exact same tool registry.
3. **Inspect (`inspect_and_profile`)**: Profiles column types, empty cells, duplicate rows, trailing whitespace in identifiers, and mixed date/currency formats.
4. **Simulate & Adapt (`simulate_repair`)**: Applies only allowlisted non-destructive edits (`"Trim identifier"`, `"Remove exact duplicates"`) on a copy. Out-of-order calls, invalid steps, or failed checks return structured feedback so the agent replans.
5. **Verify (`verify_holdout`)**: Runs 6 primary ledger checks plus a disjoint holdout batch and schema critic. Sets the authoritative verdict (`VERIFIED`, `PARTIALLY VERIFIED`, `REJECTED`, or `NEEDS EVIDENCE`).
6. **Deliver (`submit_report`)**: Rejects unsupported `"VERIFIED"` wording if verification failed, then unlocks **Approve export → Download repaired CSV** and standalone **`regression.py`** test export.

```mermaid
flowchart LR
    U[Browser UI<br/>Single-Page Workspace] -- POST /api/triage --> H
    H[server.py / api/index.py<br/>CSP · Origin · Rate Limit · Cache] -- Demo / Fallback --> D[Deterministic Planner]
    H -- Live AI --> A[Bounded Agent Loop<br/>≤ 6 turns · 12s timeout · Model Fallback]
    A <-- functionDeclarations --> G[(Gemini API<br/>gemini-3.5-flash-lite)]
    A --> T[Allowlisted Tools<br/>inspect · simulate · verify · submit]
    D --> T
    T --> S[(Authoritative AgentState<br/>operations.py Decimal Verifier)]
    S --> U
```

---

## Built-In Scenarios (Zero Upload Required)

| Scenario | Simulated Incident | Expected Outcome |
|---|---|---|
| **Settlement drift** | Trailing spaces on order IDs + 4 duplicate rows | `VERIFIED` — `Trim identifier → Remove exact duplicates`, passes 6/6 primary + holdout checks |
| **Duplicate orders** | 4 exact duplicate rows from webhook retries | `VERIFIED` — `Remove exact duplicates`, preserves every unique order and total |
| **Amount mismatch** | Order amount disagrees with bank settlement ledger | `REJECTED` — honestly blocks export and preserves original input |
| **Mixed dates & no ledger** | Mixed date formats (`YYYY-MM-DD` vs `DD/MM/YYYY`) without reference | `NEEDS EVIDENCE` — profiles risks and requests an independent ledger |

---

## Quick Start

### 1. Run Locally (Demo Mode Works With Zero API Key)

Requires **Python 3.12+**:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe server.py
```

Open **http://localhost:8000** (or run `Start-Pipeline-Medic.cmd` on Windows).

### 2. Enable Live Gemini AI Mode

Set `GEMINI_API_KEY` as a server-side environment variable before starting the server (see `.env.example`):

```powershell
$env:GEMINI_API_KEY = Read-Host -MaskInput "Gemini API key"
.\.venv\Scripts\python.exe server.py
```

Default models: `GEMINI_MODEL=gemini-3.5-flash-lite` and `GEMINI_FALLBACK_MODEL=gemini-flash-lite-latest`.

### 3. Deploy on Vercel

Configured out of the box via [`vercel.json`](vercel.json) and [`api/index.py`](api/index.py):

1. Push to GitHub (`PERO-99/Pipeline-medic-`).
2. Import the repository in **Vercel** (Framework Preset: **Other**).
3. Add `GEMINI_API_KEY` (and optionally `GEMINI_MODEL=gemini-3.5-flash-lite`) under **Settings → Environment Variables**.
4. Deploy and run the live smoke suite against your deployment URL:

```powershell
.\.venv\Scripts\python.exe scripts/smoke.py https://your-deployment.vercel.app
```

### 4. Run with Docker

```bash
docker build -t ledgerguard .
docker run --rm -p 8000:8000 -e GEMINI_API_KEY ledgerguard
```

---

## Measured Benchmarks & Tests

Reproduce all automated checks locally:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe benchmark.py
.\.venv\Scripts\python.exe scripts/smoke.py http://127.0.0.1:8000
```

### Latest Measured Results ([`benchmark-results.json`](benchmark-results.json))

| Suite / Mode | Measured Result |
|---|---|
| **Unit, HTTP & Agent Tests** | **39 / 39 passing** (`test_agent.py`, `test_http.py`, `test_operations.py`, `test_lab.py`, `test_medic.py`) |
| **Deployment Smoke Suite** | **11 / 11 passing** (`/healthz`, CSP, `X-Frame-Options: DENY`, `403`/`415`/`400`/`413` guards) |
| **Reconciliation Fixtures (400 cases)** | **100 / 100** verified repairs · **0** false accepts · **0** false rejects · `0.497 ms` mean |
| **Classic Import Suite (400 cases)** | **400 / 400** expected outcomes (`225.53 ms` total) |
| **Triage: `baseline_deterministic`** | Completion `1.0` · Verified accuracy `1.0` · False success `0.0` · `4.5` mean tool calls · `2.915 ms` |
| **Triage: `ai_assisted_scripted`** | Completion `1.0` · Verified accuracy `1.0` · False success `0.0` · `4` mean tool calls · `896` tokens |
| **Triage: `failure_fallback`** | Completion `1.0` · Verified accuracy `1.0` · False success `0.0` · Recovery rate `1.0` · `1.887 ms` |

---

## Repository Structure

```text
├── agent.py                  # Bounded multi-turn agent, tool registry, prompt guard & TTL cache
├── operations.py             # Bounded CSV/XLSX ingestion, decimal ledger arithmetic & holdout checks
├── lab.py                    # Differential rule verifier & witness minimizer (/lab)
├── engine.py                 # Synthetic import-failure fixtures (/diagnostics)
├── provider.py               # Single-turn Gemini helpers for /lab and /diagnostics
├── server.py                 # Standard-library HTTP server with security headers & rate limiting
├── api/index.py              # Vercel Python serverless entrypoint
├── vercel.json               # Vercel routing, bundle exclusions & strict edge headers
├── static/
│   ├── index.html            # Single-page LedgerGuard UI (Triage agent + Methodology)
│   ├── console.css           # Dark/light theme tokens, ambient particles & responsive layout
│   ├── console.js            # Interactive workflow, SVG chart, CSV/regression export & audit log
│   └── ...                   # Legacy /lab and /diagnostics assets
├── scripts/smoke.py          # End-to-end HTTP & security smoke verifier
├── tests/                    # 39 unit, HTTP, agent, lab & Playwright browser smoke tests
├── docs/                     # Architecture, security, testing & original-contributions docs
├── LICENSE                   # MIT License
└── THIRD_PARTY_NOTICES.md    # Dependency notices & architectural study acknowledgement
```

---

## Documentation, Attribution & Known Limitations

- **Docs**: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/SECURITY.md`](docs/SECURITY.md) · [`docs/TESTING.md`](docs/TESTING.md) · [`docs/ORIGINAL_CONTRIBUTIONS.md`](docs/ORIGINAL_CONTRIBUTIONS.md)
- **Originality & Attribution**: All Python backend modules, tool contracts, tests, and vanilla frontend workspaces in this repository were implemented independently for the data-pipeline triage domain. EcoPilot (`https://github.com/chinmaymeshram1-wq/promptwar`, MIT) was studied strictly as an architectural reference for bounded agent reliability and judge-first UX; zero EcoPilot source code was copied. See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and [`LICENSE`](LICENSE).
- **Known Limitations**:
  - In-memory `TtlCache`, rate limiter (`6`/min/client, `30`/min global), and session audit log do not persist across serverless cold starts or process restarts.
  - Financial reconciliation automatically recognizes `order_id`, `invoice_id`, `transaction_id`, `id` and `amount`, `amount_paise`, `total`, `value`; non-financial schemas require a matching reference ledger (`NEEDS EVIDENCE`).
  - Browser accessibility/layout smoke checks (`tests/browser_smoke.py`) run in CI via Playwright and were not executed locally where `playwright` is not installed.
