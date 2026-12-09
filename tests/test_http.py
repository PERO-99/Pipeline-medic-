import gzip
import json
import re
import threading
import unittest
from base64 import b64encode
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler
from typing import Any
from unittest.mock import patch

from api.index import handler as vercel_handler
from server import Handler, ThreadingHTTPServer


class QuietHandler(Handler):
    """Test handler subclass silencing HTTP request console logs."""

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress stdout request logging during unit tests."""


class ApiTests(unittest.TestCase):
    """Integration tests covering routing, auth, security headers, and API endpoints."""

    host: ThreadingHTTPServer

    @classmethod
    def setUpClass(cls) -> None:
        cls.host = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        threading.Thread(target=cls.host.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.host.shutdown()
        cls.host.server_close()

    def request(self, method, path, data=None, **headers):
        conn = HTTPConnection("127.0.0.1", self.host.server_port)
        body = data if isinstance(data, str) else (json.dumps(data) if data is not None else None)
        conn.request(method, path, body, {"Content-Type": "application/json", **headers})
        response = conn.getresponse()
        status, resp_headers, resp_body = response.status, dict(response.getheaders()), response.read()
        conn.close()
        return status, resp_headers, resp_body

    def test_assets_and_public_routes(self):
        for path in ("/", "/healthz", "/favicon.svg", "/console.css", "/console.js", "/api/scenarios", "/api/benchmark", "/api/demo/mixed", "/?v=1"):
            self.assertEqual(self.request("GET", path)[0], 200)
        self.assertEqual(self.request("GET", "/favicon.ico")[0], 204)
        for blocked in ("/.env", "/lab", "/diagnostics", "/api/cases"):
            self.assertEqual(self.request("GET", blocked)[0], 404)

    def test_vercel_rewrite_routing(self):
        st_root, _, html = self.request("GET", "/api/index?__path=/")
        self.assertEqual(st_root, 200)
        self.assertIn("LedgerGuard", html.decode("utf-8"))
        self.assertEqual(self.request("GET", "/api/index")[0], 200)
        self.assertEqual(self.request("GET", "/api/index?__path=/console.css")[0], 200)
        self.assertEqual(self.request("GET", "/api/index?__path=/healthz")[0], 200)
        self.assertEqual(self.request("GET", "/api/index?__path=/.env")[0], 404)
        st_post, _, body = self.request("POST", "/api/index?__path=/api/triage", {"goal": "Fix duplicate orders", "mode": "demo"})
        self.assertEqual(st_post, 200)
        self.assertEqual(json.loads(body)["status"], "VERIFIED")

    def test_security_headers_compression_and_accessibility_markup(self):
        self.assertTrue(issubclass(vercel_handler, BaseHTTPRequestHandler))
        status, headers, raw_html = self.request("GET", "/")
        self.assertEqual(status, 200)
        low = {k.lower(): v for k, v in headers.items()}
        self.assertEqual(low.get("x-frame-options"), "DENY")
        self.assertEqual(low.get("x-content-type-options"), "nosniff")
        self.assertEqual(low.get("cross-origin-opener-policy"), "same-origin")
        self.assertIn("form-action 'self'", low.get("content-security-policy", ""))
        html = raw_html.decode("utf-8")
        self.assertIn('<html lang="en">', html)
        self.assertIn('<meta name="description"', html)
        self.assertIn('href="/favicon.svg"', html)
        self.assertIn('href="#main"', html)
        self.assertIn('<main id="main"', html)
        self.assertIn('aria-live="polite"', html)
        self.assertIn('aria-pressed="false"', html)
        ids = re.findall(r'id="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)))

        _, _, raw_css = self.request("GET", "/console.css")
        css = raw_css.decode("utf-8")
        self.assertIn(".segment:has(input:focus-visible)", css)
        self.assertIn("prefers-reduced-motion:reduce", css)

        _, gz_hdrs, gz_body = self.request("GET", "/console.js", **{"Accept-Encoding": "gzip"})
        gz_low = {k.lower(): v for k, v in gz_hdrs.items()}
        self.assertEqual(gz_low.get("content-encoding"), "gzip")
        self.assertIn("renderResults", gzip.decompress(gz_body).decode("utf-8"))

    def test_method_not_allowed_and_invalid_requests(self):
        for method in ("PUT", "DELETE", "PATCH"):
            st, hdrs, _ = self.request(method, "/api/triage", {})
            self.assertEqual(st, 405)
            low = {k.lower(): v for k, v in hdrs.items()}
            self.assertEqual(low.get("x-frame-options"), "DENY")
            self.assertIn("default-src 'self'", low.get("content-security-policy", ""))

        self.assertEqual(self.request("POST", "/api/unknown", {})[0], 404)
        self.assertEqual(self.request("POST", "/api/triage", {}, Origin="https://other.example")[0], 403)
        self.assertEqual(self.request("POST", "/api/triage", {}, **{"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("POST", "/api/triage", "x", **{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request("POST", "/api/triage", "{oops")[0], 400)
        self.assertEqual(self.request("POST", "/api/triage", {"goal": "x", "mode": "demo"})[0], 400)
        self.assertEqual(self.request("POST", "/api/triage", {"goal": "Write a poem about blue sky", "mode": "live"})[0], 422)
        self.assertEqual(self.request("POST", "/api/triage", {"goal": "x" * 5000, "mode": "demo"})[0], 413)

    def test_triage_demo_and_upload_investigation(self):
        status, headers, body = self.request("POST", "/api/triage", {"goal": "Fix duplicate orders and trailing whitespace", "mode": "demo"})
        self.assertEqual(status, 200)
        self.assertTrue(any(k.lower() == "x-request-id" for k in headers))
        data = json.loads(body)
        self.assertEqual(data["source"], "demo")
        self.assertEqual(data["status"], "VERIFIED")
        self.assertIn("TriageRegressionTest", data["regression_test"])

        payload = {"source": {"name": "raw.csv", "data": b64encode(b"id,amount\na,100\n").decode()}}
        status, _, body = self.request("POST", "/api/investigate", payload)
        self.assertEqual(status, 200)
        up = json.loads(body)
        self.assertEqual(up["status"], "NEEDS EVIDENCE")
        self.assertEqual(up["source"], "demo")
        self.assertIn("contract", up)
        self.assertEqual(len(up["checks_detail"]), 14)
        self.assertIn("TriageRegressionTest", up["regression_test"])

        curr_payload = {
            "source": {"name": "src.csv", "data": b64encode(b"transaction_id,amount,currency\nA1,100,USD\n").decode()},
            "reference": {"name": "ref.csv", "data": b64encode(b"transaction_id,amount,currency\nA1,100,INR\n").decode()},
        }
        st_curr, _, body_curr = self.request("POST", "/api/investigate", curr_payload)
        self.assertEqual(st_curr, 200)
        self.assertEqual(json.loads(body_curr)["status"], "REJECTED")
        self.assertEqual(self.request("POST", "/api/triage", {"goal": "Fix duplicate rows", "mode": "demo", "locale": "bad"})[0], 400)

    @patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"})
    @patch("server.run_triage")
    def test_upload_live_uses_agent_and_preserves_fallback_source(self, mock_triage):
        import server

        server.BUDGET.clear()
        server.TRIAGE_CACHE._items.clear()
        mock_triage.return_value = {"status": "NEEDS EVIDENCE", "source": "fallback", "trace": [{"tool": "Planner recovery"}]}
        payload = {"planner": "gemini", "source": {"name": "raw.csv", "data": b64encode(b"id,amount\na,100\n").decode()}}
        st, hdrs, body = self.request("POST", "/api/investigate", payload)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["source"], "fallback")
        self.assertIn("x-ratelimit-remaining", {k.lower() for k in hdrs})
        server.BUDGET.clear()

    @patch.dict("os.environ", {"GEMINI_API_KEY": ""})
    def test_live_missing_key_returns_503_before_rate_limit(self):
        import server

        server.BUDGET.clear()
        for _ in range(8):
            status, _, _ = self.request("POST", "/api/triage", {"goal": "Fix duplicate orders", "mode": "live"})
            self.assertEqual(status, 503)
        server.BUDGET.clear()

    @patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"})
    @patch("server.run_triage")
    def test_live_rate_limit_ignores_spoofed_xff_locally(self, mock_triage):
        import server

        server.BUDGET.clear()
        server.TRIAGE_CACHE._items.clear()
        mock_triage.return_value = {"status": "VERIFIED", "source": "gemini", "trace": []}
        self.assertEqual(self.request("POST", "/api/triage", {"goal": "Check duplicate rows", "mode": "live"})[0], 200)
        status, _, body = self.request("POST", "/api/triage", {"goal": "Check duplicate rows", "mode": "live"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["cached"])
        mock_triage.assert_called_once()
        for i in range(5):
            self.request(
                "POST",
                "/api/triage",
                {"goal": f"Unique duplicate prompt {i}", "mode": "live"},
                **{"X-Forwarded-For": f"10.0.0.{i+1}"},
            )
        st, hdrs, _ = self.request(
            "POST",
            "/api/triage",
            {"goal": "Unique duplicate overflow", "mode": "live"},
            **{"X-Forwarded-For": "10.0.0.99"},
        )
        self.assertEqual(st, 429)
        low = {k.lower(): v for k, v in hdrs.items()}
        self.assertEqual(low.get("retry-after"), "60")
        self.assertEqual(low.get("x-ratelimit-remaining"), "0")
        server.BUDGET.clear()
        server.TRIAGE_CACHE._items.clear()

    @patch.dict("os.environ", {"MEDIC_USERS_JSON": '{"analyst":"unit-only"}'})
    def test_private_workspace_auth(self):
        st, hdrs, _ = self.request("GET", "/")
        self.assertEqual(st, 401)
        self.assertEqual({k.lower(): v for k, v in hdrs.items()}.get("x-frame-options"), "DENY")
        header = "Basic " + b64encode(b"analyst:unit-only").decode()
        self.assertEqual(self.request("GET", "/", Authorization=header)[0], 200)

    def test_proxy_headers_upload_errors_and_routes(self):
        import server

        self.assertEqual(self.request("GET", "/favicon.ico")[0], 204)
        st_demo, _, _ = self.request("GET", "/api/demo/mixed")
        self.assertEqual(st_demo, 200)
        st_v, hdrs_v, _ = self.request(
            "GET",
            "/api/index",
            **{"X-Vercel-Original-Url": "/healthz", "X-Forwarded-Proto": "https"},
        )
        self.assertEqual(st_v, 200)
        self.assertIn("strict-transport-security", {k.lower(): v for k, v in hdrs_v.items()})

        bad_payloads: tuple[Any, ...] = (
            [],
            {"mode": "bogus"},
            {"mode": "demo", "scenario_id": "unknown"},
            {"mode": "demo", "goal": "Fix duplicate orders", "locale": "yearfirst"},
        )
        for bad in bad_payloads:
            self.assertEqual(self.request("POST", "/api/triage", bad)[0], 400)

        self.assertEqual(self.request("POST", "/api/investigate", {"goal": "missing"})[0], 400)
        self.assertEqual(
            self.request("POST", "/api/investigate", {"source": {"name": "a.csv", "data": "not-b64!!!"}})[0],
            400,
        )
        valid_src = {"name": "a.csv", "data": b64encode(b"order_id,amount,currency\nTX-1,10,USD\n").decode()}
        self.assertEqual(
            self.request("POST", "/api/investigate", {"source": valid_src, "locale": "bad"})[0],
            400,
        )
        with patch.object(server.UPLOAD_SLOTS, "acquire", return_value=False):
            st_busy, hdrs_busy, _ = self.request("POST", "/api/investigate", {"source": valid_src})
            self.assertEqual(st_busy, 429)
            self.assertEqual({k.lower(): v for k, v in hdrs_busy.items()}.get("retry-after"), "10")

    @patch.dict("os.environ", {"VERCEL": "1", "GEMINI_API_KEY": "test-key"})
    @patch("server.run_triage")
    def test_upload_cache_and_proxy_budget(self, mock_triage):
        import server

        server.BUDGET.clear()
        server.TRIAGE_CACHE._items.clear()
        mock_triage.return_value = {"status": "VERIFIED", "source": "gemini", "trace": []}
        src = {"name": "u.csv", "data": b64encode(b"order_id,amount,currency\nTX-1,10,USD\n").decode()}
        st1, _, _ = self.request(
            "POST", "/api/investigate", {"planner": "gemini", "source": src}, **{"X-Real-Ip": "203.0.113.9"}
        )
        st2, _, b2 = self.request(
            "POST", "/api/investigate", {"planner": "gemini", "source": src}, **{"X-Real-Ip": "203.0.113.9"}
        )
        self.assertEqual(st1, 200)
        self.assertEqual(st2, 200)
        self.assertTrue(json.loads(b2)["cached"])
        mock_triage.assert_called_once()
        server.BUDGET.clear()
        server.TRIAGE_CACHE._items.clear()
