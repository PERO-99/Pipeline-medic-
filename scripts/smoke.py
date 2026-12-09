"""Live HTTP security, CSP header, and endpoint smoke check runner."""

import json
import sys
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit


def request(
    url: str,
    method: str = "GET",
    data: Any = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str]:
    """Issue one HTTP request and return status code, response headers, and body."""
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    body = data.encode() if isinstance(data, str) else (json.dumps(data).encode() if data is not None else None)
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read().decode("utf-8", "replace")


def main() -> None:
    """Execute the 16-check live security and API smoke suite against target BASE_URL."""
    base = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
    origin = f"{urlsplit(base).scheme}://{urlsplit(base).netloc}"
    failures = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        """Print check status and increment failure counter on assertion failure."""
        nonlocal failures
        print(f"{'PASS' if ok else 'FAIL'}  {name}{f' ({detail})' if detail else ''}")
        if not ok:
            failures += 1

    st, _, body = request(f"{base}/healthz")
    check("GET /healthz returns 200", st == 200 and '"ok": true' in body.lower(), f"status {st}")

    st, hdrs, _ = request(f"{base}/favicon.svg")
    check("GET /favicon.svg returns 200 SVG", st == 200 and "svg" in {k.lower(): v for k, v in hdrs.items()}.get("content-type", ""))

    st, hdrs, html = request(f"{base}/")
    hdrs_low = {k.lower(): v for k, v in hdrs.items()}
    csp = hdrs_low.get("content-security-policy", "")
    check("GET / serves LedgerGuard app", st == 200 and "LedgerGuard" in html, f"status {st}")
    check("Strict CSP header present", "default-src 'self'" in csp and "unsafe-inline" not in csp)
    check("X-Frame-Options is DENY", hdrs_low.get("x-frame-options") == "DENY")
    check("X-Content-Type-Options is nosniff", hdrs_low.get("x-content-type-options") == "nosniff")
    check("Cross-Origin-Opener-Policy is same-origin", hdrs_low.get("cross-origin-opener-policy") == "same-origin")

    st, hdrs, body = request(
        f"{base}/api/triage",
        method="POST",
        data={"goal": "", "scenario_id": "mixed", "mode": "demo"},
        headers={"Origin": origin},
    )
    hdrs_low = {k.lower(): v for k, v in hdrs.items()}
    parsed = json.loads(body) if body.startswith("{") else {}
    check("Demo triage returns 200 VERIFIED", st == 200 and parsed.get("status") == "VERIFIED", f"status {st}")
    check("API response carries X-Request-Id", bool(hdrs_low.get("x-request-id")))

    st, _, _ = request(
        f"{base}/api/triage",
        method="POST",
        data={"goal": "Tell me a bedtime story about dragons", "mode": "demo"},
        headers={"Origin": origin},
    )
    check("Off-domain prompt rejected (422)", st == 422, f"status {st}")

    st, _, _ = request(f"{base}/api/triage", method="POST", data={"goal": "", "scenario_id": "mixed", "mode": "demo"}, headers={"Origin": "https://evil.example"})
    check("Cross-origin POST rejected (403)", st == 403, f"status {st}")

    st, _, _ = request(f"{base}/api/triage", method="POST", data={"goal": "", "scenario_id": "mixed", "mode": "demo"}, headers={"Sec-Fetch-Site": "cross-site", "Origin": origin})
    check("Sec-Fetch-Site cross-site rejected (403)", st == 403, f"status {st}")

    st, _, _ = request(f"{base}/api/triage", method="POST", data="x", headers={"Content-Type": "text/plain", "Origin": origin})
    check("Wrong Content-Type rejected (415)", st == 415, f"status {st}")

    st, _, _ = request(f"{base}/api/triage", method="POST", data="{oops", headers={"Origin": origin})
    check("Malformed JSON rejected (400)", st == 400, f"status {st}")

    st, _, _ = request(f"{base}/api/triage", method="POST", data={"goal": "x" * 5000, "mode": "demo"}, headers={"Origin": origin})
    check("Oversized body rejected (413)", st == 413, f"status {st}")

    st, hdrs, _ = request(f"{base}/api/triage", method="PUT", data={})
    low = {k.lower(): v for k, v in hdrs.items()}
    check("Unsupported PUT rejected (405) with CSP", st == 405 and "default-src 'self'" in low.get("content-security-policy", ""), f"status {st}")

    print(f"\n{failures} check(s) failed" if failures else "\nAll smoke checks passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
