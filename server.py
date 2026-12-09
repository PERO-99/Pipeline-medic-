"""Stateless workshop server. Only bundled incidents and allowlisted assets are exposed."""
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
from engine import CASES, diagnose, local_advisor
from provider import gemini, suggest_rows, repair_advisor
from operations import demo, ingest, investigate
from lab import CONTRACTS, search, validate_rule, parse_csv

STATIC = Path(__file__).parent / "static"
BUDGET = []
LOCK = threading.Lock()
TRIAGE_CACHE = TtlCache()


def reserve_live_call(user="local"):
    with LOCK:
        now = time.monotonic()
        BUDGET[:] = [(t,u) for t,u in BUDGET if now - t < 60]
        if len(BUDGET) >= 30 or sum(u == user for _,u in BUDGET) >= 6:
            return False
        BUDGET.append((now,user))
        return True


UPLOAD_SLOTS = threading.BoundedSemaphore(3)


class Handler(BaseHTTPRequestHandler):
    def parse_request(self):
        if not super().parse_request():
            return False
        configured = os.getenv("MEDIC_USERS_JSON")
        if configured:
            try:
                credentials = self.headers.get("Authorization","")
                scheme, encoded = credentials.split(" ",1)
                user, password = base64.b64decode(encoded,validate=True).decode().split(":",1)
                secret = json.loads(configured).get(user)
                if scheme.lower()=="basic" and secret and hmac.compare_digest(secret.encode(),password.encode()):
                    self.account = user
                    return True
            except (ValueError, TypeError, AttributeError):
                pass
            self.send_response(401)
            self.send_header("WWW-Authenticate",'Basic realm="Pipeline Medic"')
            self.end_headers()
            return False
        return True


    def reply(self, code, data, mime="application/json", request_id=None):
        data = json.dumps(data).encode() if mime == "application/json" else data
        self.send_response(code)
        headers = {
            "Content-Type": mime,
            "Content-Length": str(len(data)),
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Cross-Origin-Opener-Policy": "same-origin",
            "Referrer-Policy": "no-referrer",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
        }
        if request_id:
            headers["X-Request-Id"] = request_id
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        assets = {"/lab": ("lab.html", "text/html; charset=utf-8"), "/console.css": ("console.css", "text/css"), "/console.js": ("console.js", "application/javascript"), "/diagnostics": ("classic.html", "text/html; charset=utf-8"), "/lab.js": ("lab.js", "application/javascript"), "/lab.css": ("lab.css", "text/css"), "/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "application/javascript"),
                  "/style.css": ("style.css", "text/css")}
        if path.startswith("/api/demo/") and path.split("/")[-1] in ("duplicate", "mixed", "mismatch"):
            return self.reply(200, demo(path.split("/")[-1]))
        if path == "/healthz":
            return self.reply(200, {"ok": True})
        if path == "/api/cases":
            return self.reply(200, CASES)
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
        name, mime = assets[path]
        self.reply(200, (STATIC / name).read_bytes(), mime)

    def triage_request(self, data, req_id):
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
            if not reserve_live_call(getattr(self, "account", self.client_address[0])):
                return self.reply(429, {"error": "Live request limit reached. Try again in one minute."}, request_id=req_id)
            if not os.getenv("GEMINI_API_KEY"):
                return self.reply(503, {"error": "Live AI mode is not configured on this deployment. Try Demo mode."}, request_id=req_id)
        result = run_triage(goal, scenario_id=scenario_id, mode=mode)
        result["request_id"] = req_id
        if mode == "live" and result.get("source") == "gemini":
            TRIAGE_CACHE.set(cache_key, result)
        return self.reply(200, result, request_id=req_id)

    def search_request(self, data):
        base, candidate = data["base"], data["candidate"]
        contract, seed, mode = data["contract"], data["seed"], data["mode"]
        validate_rule(base)
        validate_rule(candidate)
        if contract not in CONTRACTS or type(seed) is not int or not 1 <= seed <= 9999 or mode not in ("local", "live"):
            raise ValueError
        supplied = parse_csv(data["csv"]) if data.get("csv") else None
        suggested = None
        if mode == "live":
            if not os.getenv("GEMINI_API_KEY"):
                return self.reply(503, {"error":"Live Gemini requires a server key. Select seeded search to run offline."})
            if not reserve_live_call(getattr(self,"account",self.client_address[0])):
                return self.reply(429, {"error":"Live call limit reached. Retry in one minute."})
            try:
                suggested = suggest_rows(base, candidate, contract)
            except Exception:
                return self.reply(502, {"error":"Gemini could not supply a valid input batch. Seeded search is available."})
        start = time.perf_counter()
        result = search(base, candidate, contract, seed, suggested, supplied)
        result.update(search_ms=round((time.perf_counter()-start)*1000,2), mode=mode)
        self.reply(200, result)

    def do_POST(self):
        path = urlsplit(self.path).path
        req_id = uuid.uuid4().hex[:12]
        if path not in ("/api/run", "/api/search", "/api/investigate", "/api/triage"):
            return self.reply(404, {"error": "Unknown path"}, request_id=req_id)
        origin = self.headers.get("Origin")
        allowed_hosts = {h for h in (self.headers.get("Host"), self.headers.get("X-Forwarded-Host")) if h}
        if origin and urlsplit(origin).netloc not in allowed_hosts:
            return self.reply(403, {"error": "Origin rejected"}, request_id=req_id)
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "JSON required"}, request_id=req_id)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            limit = 2900000 if path == "/api/investigate" else 8192 if path == "/api/search" else 4096 if path == "/api/triage" else 2048
            if not 0 < length <= limit:
                return self.reply(413, {"error": "Invalid request size"}, request_id=req_id)
            data = json.loads(self.rfile.read(length))
            if path == "/api/triage":
                return self.triage_request(data, req_id)
            if path == "/api/investigate":
                if not isinstance(data,dict) or "source" not in data:
                    raise ValueError("Choose a source dataset.")
                if not UPLOAD_SLOTS.acquire(blocking=False):
                    return self.reply(429, {"error":"Three investigations are running. Retry shortly."})
                try:
                    advisor = repair_advisor if data.get("planner")=="gemini" else None
                    if advisor and not reserve_live_call(getattr(self,"account",self.client_address[0])):
                        return self.reply(429, {"error":"Live request budget reached."})
                    datasets = [ingest(data[k]) if data.get(k) else None for k in ("source","reference","holdout","holdref")]
                    if not datasets[0]:
                        raise ValueError("Choose a source file.")
                    return self.reply(200, investigate(*datasets, advisor=advisor))
                except ValueError as err:
                    return self.reply(400, {"error":str(err)[:160]})
                except Exception:
                    return self.reply(400, {"error":"Unable to parse the uploaded file. Check the format and encoding."})
                finally:
                    UPLOAD_SLOTS.release()
            if path == "/api/search":
                return self.search_request(data)
            case, seed, mode = data["case"], data["seed"], data["mode"]
            if case not in CASES or type(seed) is not int or not 1 <= seed <= 9999 or mode not in ("demo", "live"):
                raise ValueError
        except (KeyError, ValueError, TypeError) as error:
            if path in ("/api/search", "/api/triage"):
                msg = str(error)[:180] if isinstance(error, ValueError) and str(error) else "Invalid request."
                return self.reply(400, {"error": msg}, request_id=req_id)
            return self.reply(400, {"error": "Invalid incident, batch or mode"}, request_id=req_id)
        if mode == "live" and not os.getenv("GEMINI_API_KEY"):
            return self.reply(503, {"error": "Set GEMINI_API_KEY on the server or select local replay."})
        if mode == "live" and not reserve_live_call(getattr(self,"account",self.client_address[0])):
            return self.reply(429, {"error": "Live request limit reached. Try again in one minute."})
        start = time.perf_counter()
        try:
            result = diagnose(case, seed, gemini if mode == "live" else local_advisor)
        except Exception:
            return self.reply(502, {"error": "Gemini returned no usable proposal. Retry or select local replay."})
        result.update(mode=mode, duration_ms=round((time.perf_counter()-start)*1000, 2))
        self.reply(200, result)

    def _method_not_allowed(self):
        self.reply(405, {"error": "Method not allowed"})

    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8000"))), Handler).serve_forever()
