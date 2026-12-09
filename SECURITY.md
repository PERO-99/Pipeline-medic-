# Security Policy

## Reporting a Vulnerability

Open a private security advisory in GitHub (`Security -> Advisories -> Report a vulnerability`) rather than filing a public issue with exploit details.

## Threat Model & Verified Controls

| Threat | Control | Implementation | Verified By |
|---|---|---|---|
| **API key exposure** | `GEMINI_API_KEY` read only on the server; never shipped in `static/`, logs, or error bodies | `provider.py`, `server.py` | Repo secret scan + `tests/test_http.py` |
| **Prompt injection** | Untrusted input truncated (`3–600` chars), stripped of control chars & closing tags, wrapped in `<untrusted_request>` | `agent.py` | `tests/test_agent.py` (`test_prompt_injection_ignored_for_mismatch`) |
| **Unsupported AI claims** | `submit_report` rejects `"VERIFIED"`, `"all checks passed"`, or `"safe to release"` unless `verified_status == "VERIFIED"` | `agent.py` | `tests/test_agent.py` (`test_unsupported_claim_rejected`) |
| **Arbitrary repair / code exec** | Closed allowlist (`Trim identifier`, `Normalize amounts`, `Standardize ISO dates`, `Remove exact duplicates`); `eval`/`exec` never used | `operations.py`, `agent.py` | `tests/test_agent.py` (`test_unknown_tool_invalid_args_and_out_of_order_recovery`) |
| **Off-domain fake success** | Non-pipeline freeform text without CSV rows or domain terms returns HTTP `422` (`GoalRejectedError`) | `agent.py`, `server.py` | `tests/test_agent.py` + `tests/test_http.py` |
| **Malicious uploads & XXE** | `512 KiB`, `2,000` rows, `64` cols cap; XLSX rejects `<!DOCTYPE`, `<!ENTITY`, null bytes, and >3 MB expanded archives | `operations.py` | `tests/test_operations.py` |
| **Cross-site request forgery** | Rejects `Sec-Fetch-Site: cross-site` and cross-host `Origin` headers with `403`; enforces `Content-Type: application/json` | `server.py` | `tests/test_http.py` + `scripts/smoke.py` |
| **Missing headers on error routes** | `401`, `405`, `422`, `429`, `503` all emit CSP, `X-Frame-Options: DENY`, `nosniff`, `COOP: same-origin`, `Cache-Control: no-store` | `server.py`, `vercel.json` | `tests/test_http.py` |
| **Rate-limit / quota abuse** | Missing key returns `503` without consuming quota; valid calls enforce `6`/min per client & `30`/min global with `Retry-After` & `X-RateLimit-Remaining`; forwarded IPs honored only when `VERCEL=1` or `TRUST_PROXY=1` | `server.py` | `tests/test_http.py` |
| **CSV formula injection** | Escapes leading `=`, `+`, `-`, `@`, `\t`, `\r` (preserving signed numeric values) before quoting cells | `static/console.js` | `tests/frontend.test.mjs` |
