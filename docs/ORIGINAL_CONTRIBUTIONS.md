# Original Contributions & Competition Compliance

## Competition Rules Verification Status

- Public Hack2Skill PromptWars guidelines prohibit pre-existing or plagiarized submissions and require original work built for the active event.
- Because an exact event-specific derivative clause URL was not provided, LedgerGuard is implemented **100% independently** in Python and vanilla HTML/CSS/JS rather than adapting EcoPilot's TypeScript/React codebase.
- EcoPilot (`https://github.com/chinmaymeshram1-wq/promptwar`, MIT) was used strictly as an architectural study reference.

## Original Engineering Contributions

1. **Autonomous Data-Pipeline Triage Engine (`agent.py`)**: Natural-language symptom parser, allowlisted 5-tool `TOOL_HANDLERS` state machine, server-side authoritative verification state, unsupported-claim rejection in `submit_report`, bounded 6-turn Gemini function-calling loop with primary/fallback model switching, deterministic recovery, and executable `regression.py` test generation.
2. **Financial Ledger & Holdout Verifier (`operations.py`)**: Deterministic decimal reconciliation, whitespace/duplicate repair on isolated copies, disjoint holdout batch validation, and mixed date/currency/schema critic checks across CSV and XLSX files.
3. **Resilient Provider Client (`provider.py`)**: Bounded `GeminiToolClient` with automatic fallback model routing, safety threshold settings, and byte-capped response parsing.
4. **Evaluator-First Single-Page UI (`static/*`)**: Zero-upload natural-language triage workspace (`/`), interactive step-by-step trace, accessible `#liveStatus` announcements, SVG cumulative amount chart, methodology drawer, session audit log, and guarded CSV/`regression.py` exports.
5. **Adversarial & Reliability Test Suite (`tests/*`, `benchmark.py`)**: Scripted-model tests for tool rejections, turn/timeout bounds, prompt injection, unsupported claims, model fallback, HTTP/security/a11y headers, and comparative benchmarking across 400 reconciliation fixtures.
