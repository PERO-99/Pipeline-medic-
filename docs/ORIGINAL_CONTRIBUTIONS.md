# Original Contributions & Competition Compliance

## Competition Rules Verification Status

- Public Hack2Skill PromptWars guidelines prohibit pre-existing or plagiarized submissions and require original work built for the active event.
- Because an exact event-specific derivative clause URL was not provided, LedgerGuard is implemented **100% independently** in Python and vanilla HTML/CSS/JS rather than adapting EcoPilot's TypeScript/React codebase.
- EcoPilot (`https://github.com/chinmaymeshram1-wq/promptwar`, MIT) was used strictly as an architectural study reference.

## Original Engineering Contributions

1. **Autonomous Data-Pipeline Triage Engine (`agent.py`)**: Natural-language and inline-CSV parser with `422` off-domain rejection, allowlisted 4-tool state machine, server-side authoritative verification state, unsupported-claim rejection in `submit_report`, and bounded 6-turn Gemini function-calling loop with fallback model & deterministic recovery.
2. **Financial Ledger & Format Verifier (`operations.py`)**: Deterministic decimal reconciliation, whitespace/currency/ISO-date/duplicate repair on isolated copies, disjoint holdout batch validation, mixed date/currency/schema checks across CSV and XLSX files, and executable `regression.py` generation.
3. **Resilient Provider Client (`provider.py`)**: Typed `GeminiToolClient` with automatic fallback model routing, safety filters, and byte-capped response parsing.
4. **Evaluator-First Single-Page UI (`static/*`)**: Zero-upload scenario workspace (`/`), live step-by-step trace, WCAG focus-visible controls (`:has(input:focus-visible)`), `#liveStatus` ARIA live announcements, in-place export approval preserving focus & trace state, persisted dark/light theme, SVG cumulative amount chart, methodology drawer, session audit log, and guarded CSV/`regression.py` exports.
5. **Adversarial & Multi-Stack Verification (`tests/*`, `benchmark.py`)**: Scripted-model Python tests (`88%` branch coverage), native Node.js frontend/a11y tests (`tests/frontend.test.mjs`), 16-check live HTTP smoke suite (`scripts/smoke.py`), `ruff` + `pip-audit` checks, and comparative benchmarking across 400 reconciliation fixtures.
