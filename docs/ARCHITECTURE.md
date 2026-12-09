# Architecture

Pipeline Medic enforces a strict boundary between **LLM orchestration** (interpretation, tool sequencing, replanning, explanation) and **deterministic verification** (parsing, repair execution on copies, decimal ledger arithmetic, holdout replay, verdict assignment).

```
User Goal / Scenario ──▶ parse_goal() + <untrusted_request> wrapper
                                │
             ┌──────────────────┴──────────────────┐
             ▼                                     ▼
     Live Gemini Loop (<= 6 turns)         Demo / Fallback Planner
     Primary -> Fallback Model                     │
             └──────────────────┬──────────────────┘
                                ▼
                    Allowlisted Tool Registry (agent.py)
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

- `agent.py`: Bounded multi-turn agent loop, strict tool schemas, server-side `AgentState`, prompt-injection guard, primary/fallback model switching, deterministic recovery, and `TtlCache`.
- `operations.py`: Bounded CSV/XLSX ingestion (512 KiB, 2,000 rows, 64 columns, XML safety checks), decimal ledger arithmetic, 6-point primary verification, disjoint holdout verification, and schema/date/currency issue detection.
- `lab.py`: Declarative rule differential verifier (`dedupe`, `require`, `round_amount`), delta-debugging witness minimization across 128 seeded batches, and executable `regression.py` export.
- `engine.py`: Four reproducible synthetic import-failure fixtures (`channel`, `rename`, `units`, `ambiguous`) for `/diagnostics`.
- `provider.py`: Bounded single-call Gemini helpers for `/lab` and `/diagnostics`.
- `server.py`: Standard-library `ThreadingHTTPServer` enforcing CSP, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, same-origin POST validation, request size caps, Basic auth (`MEDIC_USERS_JSON`), rate limiting, and `X-Request-Id`.
