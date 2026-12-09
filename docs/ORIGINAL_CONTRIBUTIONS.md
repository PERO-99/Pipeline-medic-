# Original Contributions & Competition Compliance

## Competition Rules Verification Status

- Public Hack2Skill PromptWars guidelines prohibit pre-existing or plagiarized submissions and require original work built for the active event.
- Because an exact event-specific derivative clause URL was not provided, Pipeline Medic is implemented **100% independently** in Python and vanilla HTML/CSS/JS rather than adapting EcoPilot's TypeScript/React codebase.
- EcoPilot (`https://github.com/chinmaymeshram1-wq/promptwar`, MIT) was used strictly as an architectural study reference.

## Original Engineering Contributions

1. **Autonomous Data-Pipeline Triage Engine (`agent.py`)**: Natural-language symptom parser, allowlisted 5-tool state machine, server-side authoritative verification state, unsupported-claim rejection in `submit_report`, bounded 6-turn Gemini function-calling loop with primary/fallback model switching and deterministic recovery.
2. **Financial Ledger & Holdout Verifier (`operations.py`)**: Deterministic decimal reconciliation, whitespace/duplicate repair on isolated copies, disjoint holdout batch validation, and mixed date/currency/schema critic checks across CSV and XLSX files.
3. **Counterexample Lab (`lab.py`)**: Differential rule testing and witness minimization exporting standalone `unittest` regressions (`regression.py`).
4. **Evaluator-First Multi-Workspace UI (`static/*`)**: Zero-upload natural-language triage workspace (`/`), interactive step-by-step progress, SVG cumulative amount chart, Counterexample Lab (`/lab`), and Import Diagnostics (`/diagnostics`).
5. **Adversarial & Reliability Test Suite (`tests/test_agent.py`, `benchmark.py`)**: Scripted-model tests for tool rejections, turn/timeout bounds, prompt injection, unsupported claims, model fallback, and comparative benchmarking.
