# Architecture

LedgerGuard enforces a strict boundary between **LLM orchestration** (interpretation, tool sequencing, replanning, explanation) and **deterministic verification** (parsing, repair execution on copies, currency/date normalization, decimal ledger arithmetic, holdout replay, verdict assignment).

```
User Goal / Inline CSV / Upload ──▶ parse_goal() (422 off-domain guard) + <untrusted_request>
                                        │
                     ┌──────────────────┴──────────────────┐
                     ▼                                     ▼
             Live Gemini Loop (<= 6 turns)         Demo / Fallback Planner
             Primary -> Fallback Model                     │
                     └──────────────────┬──────────────────┘
                                        ▼
                            Allowlisted TOOL_HANDLERS (agent.py)
               inspect_and_profile -> simulate_repair -> verify_holdout -> submit_report
                                        │
                                        ▼
                     Server-Side Authoritative State (operations.py)
               6 Primary Checks + Disjoint Holdout Check + Format/Schema Critic
                                        │
                                        ▼
              Grounded Result + Execution Trace + CSV / regression.py Export
```

## Core Modules

- `agent.py`: Typed multi-turn agent loop, 4-tool schema (`FUNCTION_DECLARATIONS`), `GoalRejectedError` (`422`), inline CSV extraction, `TOOL_HANDLERS` dispatch, `AgentState`, unsupported-claim guard, primary/fallback model switching, deterministic recovery, and `TtlCache`.
- `operations.py`: Typed CSV/XLSX ingestion (`ingest`, `ingest_text`; 512 KiB, 2,000 rows, 64 columns, XML safety checks), formal `build_contract()` header/unit/date contract, 4 allowlisted repairs preserving currency semantics (`Trim identifier`, `Normalize amounts`, `Standardize ISO dates`, `Remove exact duplicates`), 14 structured checks (`evaluate_checks`) covering currency/unit/date/ID/Decimal amounts/holdout, bounded subset search (`candidate_plans_for_rows`), and `build_regression_test`.
- `provider.py`: `GeminiToolClient` (`gemini-3.5-flash-lite` primary, `gemini-flash-lite-latest` fallback, `BLOCK_MEDIUM_AND_ABOVE` safety filters, capped 131,072-byte response read, configurable timeouts).
- `server.py`: Standard-library `ThreadingHTTPServer` & Vercel `api/index.py` handler serving `/`, `/favicon.svg`, `/api/triage`, `/api/investigate`, `/api/scenarios`, `/api/benchmark`, and `/api/demo/{case}` with gzip compression, strict CSP across `401`/`405`/`422`/`429`, `Sec-Fetch-Site` + `Origin` checks, proxy-gated rate limiting (`503` before `429`), Basic auth (`MEDIC_USERS_JSON`), and `X-Request-Id`.
