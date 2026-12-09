import base64
import gzip
import hashlib
import hmac
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from agent import SCENARIOS, GoalRejectedError, TtlCache, parse_goal, run_triage
from operations import demo, ingest
from provider import DEFAULT_MODEL

STATIC = Path(__file__).parent / "static"
BUDGET: list[tuple[float, str]] = []
LOCK = threading.Lock()
TRIAGE_CACHE = TtlCache()
UPLOAD_SLOTS = threading.BoundedSemaphore(3)
FAVICON_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    b'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
    b'<stop offset="0" stop-color="#1d4ed8"/><stop offset="1" stop-color="#0ea5e9"/>'
    b'</linearGradient></defs>'
    b'<rect width="32" height="32" rx="8" fill="url(#g)"/>'
    b'<path d="M6 17c3-5 7 4 10-1s7 4 10-1" fill="none" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/>'
    b"</svg>"
)


def reserve_live_call(user: str = "local") -> tuple[bool, int]:
    with LOCK:
        now = time.monotonic()
        BUDGET[:] = [(t, u) for t, u in BUDGET if now - t < 60]
        global_used = len(BUDGET)
        user_used = sum(u == user for _, u in BUDGET)
        if global_used >= 30 or user_used >= 6:
            return False, 0
        BUDGET.append((now, user))
        return True, min(6 - (user_used + 1), 30 - (global_used + 1))


class Handler(BaseHTTPRequestHandler):
    def _client_key(self) -> str:
        account = getattr(self, "account", None)
        if account:
            return str(account)
        if os.getenv("VERCEL") == "1" or os.getenv("TRUST_PROXY") == "1":
            forwarded = self.headers.get("X-Real-Ip") or self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            if forwarded:
                return forwarded
        return self.client_address[0] if self.client_address else "local"

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        configured = os.getenv("MEDIC_USERS_JSON")
        if configured:
            try:
                credentials = self.headers.get("Authorization", "")
                scheme, encoded = credentials.split(" ", 1)
                user, password = base64.b64decode(encoded, validate=True).decode().split(":", 1)
                secret = json.loads(configured).get(user)
                if scheme.lower() == "basic" and isinstance(secret, str) and hmac.compare_digest(secret.encode(), password.encode()):
                    self.account = user
                    return True
            except (ValueError, TypeError, AttributeError):
                pass
            self.reply(
                401,
                {"error": "Authentication required."},
                extra_headers={"WWW-Authenticate": 'Basic realm="LedgerGuard"'},
            )
            return False
        return True

    def reply(
        self,
        code: int,
        data: Any,
        mime: str = "application/json",
        request_id: str | None = None,
        cache_control: str = "no-store",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        raw = json.dumps(data).encode() if mime == "application/json" else data
        accepts_gzip = "gzip" in self.headers.get("Accept-Encoding", "").lower()
        compress = accepts_gzip and len(raw) > 1024 and (mime.startswith("application/") or mime.startswith("text/") or "svg" in mime)
        payload = gzip.compress(raw, compresslevel=5) if compress else raw
        self.send_response(code)
        headers = {
            "Content-Type": mime,
            "Content-Length": str(len(payload)),
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "X-DNS-Prefetch-Control": "off",
            "Cross-Origin-Opener-Policy": "same-origin",
            "Referrer-Policy": "no-referrer",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Cache-Control": cache_control,
            "Vary": "Accept-Encoding",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
        }
        if compress:
            headers["Content-Encoding"] = "gzip"
        if self.headers.get("X-Forwarded-Proto") == "https":
            headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"
        if request_id:
            headers["X-Request-Id"] = request_id
        if extra_headers:
            headers.update(extra_headers)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def _request_path(self) -> str:
        parts = urlsplit(self.path)
        if parts.path == "/api/index":
            qs = parse_qs(parts.query, keep_blank_values=True)
            if qs.get("__path"):
                target = urlsplit(qs["__path"][0]).path
                return target if target.startswith("/") else "/" + target
            for hdr in ("X-Vercel-Original-Url", "X-Invoke-Path", "X-Matched-Path"):
                val = self.headers.get(hdr)
                if val:
                    candidate = urlsplit(val).path
                    if candidate and not candidate.startswith("/api/index"):
                        return candidate
            return "/"
        return parts.path

    def do_GET(self) -> None:
        path = self._request_path()
        assets = {
            "/": ("index.html", "text/html; charset=utf-8", "no-store"),
            "/console.css": ("console.css", "text/css; charset=utf-8", "public, max-age=300"),
            "/console.js": ("console.js", "application/javascript; charset=utf-8", "public, max-age=300"),
        }
        if path == "/healthz":
            return self.reply(200, {"ok": True})
        if path == "/favicon.svg":
            return self.reply(200, FAVICON_SVG, "image/svg+xml", cache_control="public, max-age=300")
        if path == "/favicon.ico":
            return self.reply(204, b"", "image/x-icon", cache_control="public, max-age=300")
        if path.startswith("/api/demo/") and path.split("/")[-1] in ("duplicate", "mixed", "mismatch"):
            return self.reply(200, demo(path.split("/")[-1]))
        if path == "/api/scenarios":
            return self.reply(200, SCENARIOS, cache_control="public, max-age=60")
        if path == "/api/benchmark":
            bench_path = Path(__file__).parent / "benchmark-results.json"
            if bench_path.exists():
                return self.reply(200, json.loads(bench_path.read_text(encoding="utf-8")), cache_control="public, max-age=60")
            return self.reply(404, {"error": "Benchmark unavailable"})
        if path not in assets:
            return self.reply(404, {"error": "Unknown path"})
        name, mime, cache = assets[path]
        self.reply(200, (STATIC / name).read_bytes(), mime, cache_control=cache)

    def _triage_request(self, data: Any, req_id: str) -> None:
        if not isinstance(data, dict):
            raise ValueError("Invalid triage payload.")
        mode = data.get("mode", "demo")
        if mode not in ("demo", "live"):
            raise ValueError("Mode must be demo or live.")
        scenario_id = data.get("scenario_id")
        if scenario_id is not None and scenario_id not in SCENARIOS:
            raise ValueError("Unknown built-in scenario.")
        goal = str(data.get("goal", ""))
        locale = data.get("locale")
        if locale is not None and locale not in ("dayfirst", "monthfirst"):
            raise ValueError("Locale must be dayfirst or monthfirst.")
        parse_goal(goal, scenario_id=scenario_id)
        active_model = os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
        cache_key = f"triage|{active_model}|{scenario_id or ''}|{locale or ''}|{goal.strip().lower()}"
        rate_headers: dict[str, str] | None = None
        if mode == "live":
            cached = TRIAGE_CACHE.get(cache_key)
            if cached:
                cached.update(cached=True, elapsed=0.0, request_id=req_id)
                return self.reply(200, cached, request_id=req_id)
            if not os.getenv("GEMINI_API_KEY"):
                return self.reply(503, {"error": "Live AI mode is not configured on this deployment. Try Demo mode."}, request_id=req_id)
            allowed, remaining = reserve_live_call(self._client_key())
            if not allowed:
                return self.reply(
                    429,
                    {"error": "Live request limit reached. Try again in one minute."},
                    request_id=req_id,
                    extra_headers={"Retry-After": "60", "X-RateLimit-Remaining": "0"},
                )
            rate_headers = {"X-RateLimit-Remaining": str(remaining)}
        result = run_triage(goal, scenario_id=scenario_id, mode=mode, locale=locale)
        result["request_id"] = req_id
        if mode == "live" and result.get("source") == "gemini":
            TRIAGE_CACHE.set(cache_key, result)
        return self.reply(200, result, request_id=req_id, extra_headers=rate_headers)

    def _investigate_request(self, data: Any, req_id: str) -> None:
        if not isinstance(data, dict) or not data.get("source"):
            raise ValueError("Choose a source dataset.")
        if not UPLOAD_SLOTS.acquire(blocking=False):
            return self.reply(
                429,
                {"error": "Three investigations are running. Retry shortly."},
                request_id=req_id,
                extra_headers={"Retry-After": "10"},
            )
        try:
            mode = "live" if data.get("planner") == "gemini" else "demo"
            locale = data.get("locale")
            if locale is not None and locale not in ("dayfirst", "monthfirst"):
                raise ValueError("Locale must be dayfirst or monthfirst.")
            datasets_raw = [ingest(data[k]) if data.get(k) else None for k in ("source", "reference", "holdout", "holdref")]
            if not datasets_raw[0]:
                raise ValueError("Choose a source file.")
            datasets = (datasets_raw[0], datasets_raw[1], datasets_raw[2], datasets_raw[3])
            goal_text = str(data.get("goal") or "").strip() or (
                f"Diagnose uploaded dataset {data['source'].get('name', 'upload.csv')}, simulate permitted repairs on a copy, and verify against available reference ledgers."
            )
            rate_headers: dict[str, str] | None = None
            digest = hashlib.sha256(json.dumps(datasets, sort_keys=True).encode()).hexdigest()[:16]
            active_model = os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
            cache_key = f"upload|{active_model}|{locale or ''}|{digest}|{goal_text.lower()}"
            if mode == "live":
                cached = TRIAGE_CACHE.get(cache_key)
                if cached:
                    cached.update(cached=True, elapsed=0.0, request_id=req_id)
                    return self.reply(200, cached, request_id=req_id)
                if not os.getenv("GEMINI_API_KEY"):
                    return self.reply(503, {"error": "Live AI mode is not configured on this deployment. Try local planner."}, request_id=req_id)
                allowed, remaining = reserve_live_call(self._client_key())
                if not allowed:
                    return self.reply(
                        429,
                        {"error": "Live request budget reached."},
                        request_id=req_id,
                        extra_headers={"Retry-After": "60", "X-RateLimit-Remaining": "0"},
                    )
                rate_headers = {"X-RateLimit-Remaining": str(remaining)}
            result = run_triage(goal_text, mode=mode, datasets=datasets, locale=locale)
            result["dataset_name"] = data["source"].get("name", "upload.csv")
            result["request_id"] = req_id
            if mode == "live" and result.get("source") == "gemini":
                TRIAGE_CACHE.set(cache_key, result)
            return self.reply(200, result, request_id=req_id, extra_headers=rate_headers)
        except ValueError as err:
            return self.reply(400, {"error": str(err)[:160]}, request_id=req_id)
        except Exception:
            return self.reply(400, {"error": "Unable to parse the uploaded file. Check the format and encoding."}, request_id=req_id)
        finally:
            UPLOAD_SLOTS.release()

    def do_POST(self) -> None:
        path = self._request_path()
        req_id = uuid.uuid4().hex[:12]
        if path not in ("/api/triage", "/api/investigate"):
            return self.reply(404, {"error": "Unknown path"}, request_id=req_id)
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return self.reply(403, {"error": "Origin rejected"}, request_id=req_id)
        origin = self.headers.get("Origin")
        allowed_hosts = {h for h in (self.headers.get("Host"), self.headers.get("X-Forwarded-Host")) if h}
        if origin and urlsplit(origin).netloc not in allowed_hosts:
            return self.reply(403, {"error": "Origin rejected"}, request_id=req_id)
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "JSON required"}, request_id=req_id)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            limit = 2900000 if path == "/api/investigate" else 4096
            if not 0 < length <= limit:
                return self.reply(413, {"error": "Invalid request size"}, request_id=req_id)
            data = json.loads(self.rfile.read(length))
            if path == "/api/triage":
                return self._triage_request(data, req_id)
            return self._investigate_request(data, req_id)
        except GoalRejectedError as error:
            return self.reply(422, {"error": str(error)[:220]}, request_id=req_id)
        except (KeyError, ValueError, TypeError) as error:
            msg = str(error)[:180] if isinstance(error, ValueError) and str(error) else "Invalid request."
            return self.reply(400, {"error": msg}, request_id=req_id)

    def _method_not_allowed(self) -> None:
        req_id = uuid.uuid4().hex[:12]
        self.reply(
            405,
            {"error": "Method not allowed"},
            request_id=req_id,
            extra_headers={"Allow": "GET, POST"},
        )

    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8000"))), Handler).serve_forever()
