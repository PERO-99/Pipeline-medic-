import base64
import hmac
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from agent import SCENARIOS, TtlCache, run_triage
from operations import demo, ingest, investigate
from provider import repair_advisor

STATIC = Path(__file__).parent / "static"
BUDGET = []
LOCK = threading.Lock()
TRIAGE_CACHE = TtlCache()
UPLOAD_SLOTS = threading.BoundedSemaphore(3)


def reserve_live_call(user="local"):
    with LOCK:
        now = time.monotonic()
        BUDGET[:] = [(t, u) for t, u in BUDGET if now - t < 60]
        if len(BUDGET) >= 30 or sum(u == user for _, u in BUDGET) >= 6:
            return False
        BUDGET.append((now, user))
        return True


class Handler(BaseHTTPRequestHandler):
    def _client_key(self):
        forwarded = self.headers.get("X-Real-Ip") or self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        return getattr(self, "account", None) or forwarded or self.client_address[0]

    def parse_request(self):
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
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="LedgerGuard"')
            self.end_headers()
            return False
        return True

    def reply(self, code, data, mime="application/json", request_id=None, cache_control="no-store"):
        data = json.dumps(data).encode() if mime == "application/json" else data
        self.send_response(code)
        headers = {
            "Content-Type": mime,
            "Content-Length": str(len(data)),
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "X-DNS-Prefetch-Control": "off",
            "Cross-Origin-Opener-Policy": "same-origin",
            "Referrer-Policy": "no-referrer",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Cache-Control": cache_control,
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
        }
        if self.headers.get("X-Forwarded-Proto") == "https":
            headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"
        if request_id:
            headers["X-Request-Id"] = request_id
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        assets = {
            "/": ("index.html", "text/html; charset=utf-8", "no-store"),
            "/console.css": ("console.css", "text/css; charset=utf-8", "public, max-age=300"),
            "/console.js": ("console.js", "application/javascript; charset=utf-8", "public, max-age=300"),
        }
        if path == "/healthz":
            return self.reply(200, {"ok": True})
        if path.startswith("/api/demo/") and path.split("/")[-1] in ("duplicate", "mixed", "mismatch"):
            return self.reply(200, demo(path.split("/")[-1]))
        if path == "/api/scenarios":
            return self.reply(200, SCENARIOS)
        if path == "/api/benchmark":
            bench_path = Path(__file__).parent / "benchmark-results.json"
            if bench_path.exists():
                return self.reply(200, json.loads(bench_path.read_text(encoding="utf-8")))
            return self.reply(404, {"error": "Benchmark unavailable"})
        if path == "/favicon.ico":
            return self.reply(204, b"", "image/x-icon")
        if path not in assets:
            return self.reply(404, {"error": "Unknown path"})
        name, mime, cache = assets[path]
        self.reply(200, (STATIC / name).read_bytes(), mime, cache_control=cache)

    def _triage_request(self, data, req_id):
        if not isinstance(data, dict):
            raise ValueError("Invalid triage payload.")
        mode = data.get("mode", "demo")
        if mode not in ("demo", "live"):
            raise ValueError("Mode must be demo or live.")
        scenario_id = data.get("scenario_id")
        if scenario_id is not None and scenario_id not in SCENARIOS:
            raise ValueError("Unknown built-in scenario.")
        goal = data.get("goal", "")
        cache_key = f"{scenario_id or ''}|{str(goal).strip().lower()}"
        if mode == "live":
            cached = TRIAGE_CACHE.get(cache_key)
            if cached:
                cached.update(cached=True, elapsed=0.0, request_id=req_id)
                return self.reply(200, cached, request_id=req_id)
            if not os.getenv("GEMINI_API_KEY"):
                return self.reply(503, {"error": "Live AI mode is not configured on this deployment. Try Demo mode."}, request_id=req_id)
            if not reserve_live_call(self._client_key()):
                return self.reply(429, {"error": "Live request limit reached. Try again in one minute."}, request_id=req_id)
        result = run_triage(goal, scenario_id=scenario_id, mode=mode)
        result["request_id"] = req_id
        if mode == "live" and result.get("source") == "gemini":
            TRIAGE_CACHE.set(cache_key, result)
        return self.reply(200, result, request_id=req_id)

    def _investigate_request(self, data, req_id):
        if not isinstance(data, dict) or "source" not in data:
            raise ValueError("Choose a source dataset.")
        if not UPLOAD_SLOTS.acquire(blocking=False):
            return self.reply(429, {"error": "Three investigations are running. Retry shortly."}, request_id=req_id)
        try:
            advisor = repair_advisor if data.get("planner") == "gemini" else None
            if advisor:
                if not os.getenv("GEMINI_API_KEY"):
                    return self.reply(503, {"error": "Live AI mode is not configured on this deployment. Try local planner."}, request_id=req_id)
                if not reserve_live_call(self._client_key()):
                    return self.reply(429, {"error": "Live request budget reached."}, request_id=req_id)
            datasets = [ingest(data[k]) if data.get(k) else None for k in ("source", "reference", "holdout", "holdref")]
            if not datasets[0]:
                raise ValueError("Choose a source file.")
            return self.reply(200, investigate(*datasets, advisor=advisor), request_id=req_id)
        except ValueError as err:
            return self.reply(400, {"error": str(err)[:160]}, request_id=req_id)
        except Exception:
            return self.reply(400, {"error": "Unable to parse the uploaded file. Check the format and encoding."}, request_id=req_id)
        finally:
            UPLOAD_SLOTS.release()

    def do_POST(self):
        path = urlsplit(self.path).path
        req_id = uuid.uuid4().hex[:12]
        if path not in ("/api/triage", "/api/investigate"):
            return self.reply(404, {"error": "Unknown path"}, request_id=req_id)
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
        except (KeyError, ValueError, TypeError) as error:
            msg = str(error)[:180] if isinstance(error, ValueError) and str(error) else "Invalid request."
            return self.reply(400, {"error": msg}, request_id=req_id)

    def _method_not_allowed(self):
        self.send_response(405)
        self.send_header("Allow", "GET, POST")
        self.send_header("Content-Type", "application/json")
        body = json.dumps({"error": "Method not allowed"}).encode()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8000"))), Handler).serve_forever()
