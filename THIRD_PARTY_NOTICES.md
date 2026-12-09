# Third-Party Notices and Architectural Acknowledgements

## 1. Runtime and Development Dependencies

- **openpyxl (`3.1.5`)** — MIT License. Used in `operations.py` for bounded, read-only parsing of active `.xlsx` sheets with XML entity/DOCTYPE rejection.
- **Playwright** (optional, CI/test only) — Apache-2.0 License. Used in `tests/browser_smoke.py` for multi-viewport browser journey verification.

## 2. Architectural Study Reference (No Source Code Copied)

- **EcoPilot** (`https://github.com/chinmaymeshram1-wq/promptwar`, MIT License, Copyright (c) 2026 Chinmay Meshram):
  - Studied solely as a public reference for PromptWars engineering patterns: separating LLM planning from deterministic computation, zero-upload demo parity, bounded multi-turn tool-calling loops with fallback models, `<untrusted>` prompt delimiter wrapping, TTL caching for verified runs, and clear documentation/testing practices.
  - **Zero source code from EcoPilot was copied or adapted into Pipeline Medic.** All backend modules (`agent.py`, `operations.py`, `lab.py`, `engine.py`, `provider.py`, `server.py`), schemas, tools, UI assets (`static/*`), and tests (`tests/*`) are implemented independently in Python and vanilla HTML/CSS/JS for the data-pipeline triage and verification domain.
