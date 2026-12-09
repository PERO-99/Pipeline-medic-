import json
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch
from server import Handler, ThreadingHTTPServer


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.host = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        threading.Thread(target=cls.host.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.host.shutdown()
        cls.host.server_close()

    def request(self, method, path, data=None, **headers):
        conn = HTTPConnection("127.0.0.1", self.host.server_port)
        conn.request(method, path, json.dumps(data) if data is not None else None,
                     {"Content-Type": "application/json", **headers})
        response = conn.getresponse()
        status, body = response.status, response.read()
        conn.close()
        return status, body

    def test_assets_and_public_routes(self):
        for path in ("/", "/healthz", "/lab", "/diagnostics", "/console.css", "/console.js", "/lab.css", "/lab.js",
                     "/style.css", "/app.js", "/api/cases", "/api/scenarios", "/api/benchmark", "/?v=1"):
            self.assertEqual(self.request("GET", path)[0], 200)
        self.assertEqual(self.request("GET", "/favicon.ico")[0], 204)
        self.assertEqual(self.request("GET", "/.env")[0], 404)

    def test_vercel_entrypoint_and_security_headers(self):
        from http.server import BaseHTTPRequestHandler
        from api.index import handler as vercel_handler

        self.assertTrue(issubclass(vercel_handler, BaseHTTPRequestHandler))
        conn = HTTPConnection("127.0.0.1", self.host.server_port)
        conn.request("GET", "/")
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(resp.getheader("Cross-Origin-Opener-Policy"), "same-origin")
        self.assertIn("form-action 'self'", resp.getheader("Content-Security-Policy"))

    def test_demo(self):
        status, body = self.request("POST", "/api/run", {"case":"channel","seed":42,"mode":"demo"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "Verified repair")

    def test_invalid_requests(self):
        for data in ({}, {"seed":True,"case":"channel","mode":"demo"}, [], {"x":"x"*3000}):
            self.assertIn(self.request("POST", "/api/run", data)[0], (400,413))
        self.assertEqual(self.request("POST", "/api/run", {}, Origin="https://other.example")[0],403)

    @patch.dict("os.environ", {"GEMINI_API_KEY":""})
    def test_live_missing_key(self):
        self.assertEqual(self.request("POST","/api/run", {"seed":1,"case":"units","mode":"live"})[0],503)

    def test_search_api(self):
        request = {"base":[],"candidate":[{"require":"channel"}],"contract":"ids","seed":12,"mode":"local"}
        status, body = self.request("POST","/api/search",request)
        self.assertEqual(status,200)
        self.assertTrue(json.loads(body)["found"])
        self.assertEqual(self.request("POST","/api/search",dict(request,candidate=[{"execute":"bad"}]))[0],400)

    @patch.dict("os.environ", {"GEMINI_API_KEY":"test-only"})
    @patch("server.suggest_rows",return_value=[{"order_id":"X","channel":"","customer":"Z","amount":1}])
    def test_live_suggestion_is_replayed(self, provider):
        status, body = self.request("POST","/api/search",{"base":[],"candidate":[{"require":"channel"}],
                                   "contract":"ids","seed":7,"mode":"live"})
        self.assertEqual(status,200)
        result = json.loads(body)
        self.assertEqual(result["rows"][0]["order_id"],"X")
        self.assertEqual(result["attempts"],1)
        provider.assert_called_once()

    def test_uploaded_investigation_and_dashboard(self):
        from base64 import b64encode
        payload = {"source":{"name":"raw.csv","data":b64encode(b"id,amount\na,100\n").decode()}}
        status, body = self.request("POST","/api/investigate",payload)
        self.assertEqual(status,200)
        self.assertEqual(json.loads(body)["status"],"NEEDS EVIDENCE")
        self.assertEqual(self.request("GET","/api/demo/mixed")[0],200)
        self.assertIn(b"LedgerGuard", self.request("GET", "/")[1])
        self.assertEqual(self.request("GET","/lab")[0],200)

    @patch.dict("os.environ", {"MEDIC_USERS_JSON":'{"analyst":"unit-only"}'})
    def test_private_workspace_auth(self):
        from base64 import b64encode
        self.assertEqual(self.request("GET","/")[0],401)
        header="Basic "+b64encode(b"analyst:unit-only").decode()
        self.assertEqual(self.request("GET","/",Authorization=header)[0],200)

    def test_triage_demo_validation_and_cache(self):
        status, body = self.request("POST", "/api/triage", {"goal": "Fix duplicate orders and trailing whitespace", "mode": "demo"})
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["source"], "demo")
        self.assertEqual(data["status"], "VERIFIED")
        self.assertEqual(self.request("POST", "/api/triage", {"goal": "x", "mode": "demo"})[0], 400)
        self.assertEqual(self.request("POST", "/api/triage", {"goal": "x" * 5000, "mode": "demo"})[0], 413)

    @patch.dict("os.environ", {"GEMINI_API_KEY": ""})
    def test_triage_live_missing_key_and_rate_limit(self):
        import server
        server.BUDGET.clear()
        status, _ = self.request("POST", "/api/triage", {"goal": "Fix duplicate orders", "mode": "live"})
        self.assertEqual(status, 503)
        for _ in range(5):
            self.request("POST", "/api/triage", {"goal": "Fix duplicate orders", "mode": "live"})
        self.assertEqual(self.request("POST", "/api/triage", {"goal": "Fix duplicate orders", "mode": "live"})[0], 429)
        server.BUDGET.clear()
