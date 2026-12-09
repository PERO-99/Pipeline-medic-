# Architecture

LedgerGuard enforces a strict boundary between **LLM orchestration** (interpretation, tool sequencing, replanning, explanation) and **deterministic verification** (parsing, repair execution on copies, decimal ledger arithmetic, holdout replay, verdict assignment).

```
User Goal / Scenario ──▶ parse_goal() + <untrusted_request> wrapper
                                │
             ┌──────────────────┴──────────────────┐
             ▼                                     ▼
     Live Gemini Loop (<= 6 turns)         Demo / Fallback Planner
     Primary -> Fallback Model                     │
             └──────────────────┬──────────────────┘
                                ▼
                    Allowlisted TOOL_HANDLERS (agent.py)
        load_dataset -> inspect_and_profile -> simulate_repair -> verify_holdout -> submit_report
                                │
                                ▼
             Server-Side Authoritative State (operations.py)
       6 Primary Checks + Disjoint Holdout Check + Schema/Date Critic
                                │
                                ▼
      Grounded Result + Execution Trace + Optional CSV / regression.py Export
```

## Core Modules

- `agent.py`: Bounded multi-turn agent loop, strict tool schemas, modular `TOOL_HANDLERS` dispatch, server-side `AgentState`, prompt-injection guard, primary/fallback model switching, deterministic recovery, `TtlCache`, and `_build_regression_test`.
- `operations.py`: Bounded CSV/XLSX ingestion (512 KiB, 2,000 rows, 64 columns, XML safety checks), decimal ledger arithmetic, 6-point primary verification, disjoint holdout verification, and schema/date/currency issue detection.
- `provider.py`: `GeminiToolClient` (`gemini-3.5-flash-lite` primary, `gemini-flash-lite-latest` fallback, `BLOCK_MEDIUM_AND_ABOVE` safety filters, capped response reads, configurable timeouts) and `repair_advisor`.
- `server.py`: Standard-library `ThreadingHTTPServer` & WSGI handler enforcing strict CSP, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Opener-Policy: same-origin`, `Referrer-Policy`, `Permissions-Policy`, conditional `Strict-Transport-Security`, same-origin `POST` validation, `405` method guards, request size caps, Basic auth (`MEDIC_USERS_JSON`), rate limiting (`503` before `429`), and `X-Request-Id`.
