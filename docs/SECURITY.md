# Security Design

- **Credential Isolation**: `GEMINI_API_KEY` and `MEDIC_USERS_JSON` are read exclusively on the server; never shipped in `static/` or returned in responses or error messages.
- **No Arbitrary Code Execution**: Rules and repairs use closed allowlists (`"Trim identifier"`, `"Remove exact duplicates"`, `dedupe`, `require`, `round_amount`). Model outputs never pass to `eval` or shell commands.
- **Prompt Injection Defense**: Natural-language goals are length-bounded (3–600 chars), stripped of control characters, wrapped in `<untrusted_request>` tags, and cannot modify `AgentState` rows, plans, or `verified_status`. `submit_report` rejects false verification claims when `verified_status != "VERIFIED"`.
- **Upload & Workbook Hardening**: File uploads are capped at 512 KiB, 2,000 rows, and 64 columns; XLSX archives reject `<!DOCTYPE`, `<!ENTITY`, null bytes, and zip-bomb sizes before `openpyxl` read-only parsing.
- **Transport & Browser Hardening**: Same-origin `Origin`/`Host` validation on `POST`, strict `Content-Type: application/json`, payload size caps (`2048` / `4096` / `8192` / `2900000` bytes), `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, text-only DOM rendering (`textContent`), and CSV formula-injection escaping (`'=`, `+`, `-`, `@` prefix protection).
- **Abuse Controls**: Per-client (`6`/min) and global (`30`/min) live-call rate limiter, plus bounded upload concurrency (`BoundedSemaphore(3)`).
