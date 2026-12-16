"""Tests: python3 -m unittest -v  (standard library only; a local HTTP server stands in for the API)."""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import mcpforlaw

ROOT = Path(__file__).resolve().parent
TOOLS = json.loads((ROOT / "tools.json").read_text(encoding="utf-8"))["tools"]


class Api(BaseHTTPRequestHandler):
    """Records each request; answers from Api.plan (path -> list of (status, body))."""

    calls: list = []
    plan: dict = {}

    def log_message(self, *a):
        pass

    def _answer(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        Api.calls.append({"method": self.command, "path": self.path, "body": body, "auth": self.headers.get("Authorization"),
                          "ua": self.headers.get("User-Agent")})
        queue = Api.plan.get(self.path) or [(200, {"ok": True, "echo": body})]
        status, out = queue.pop(0) if len(queue) > 1 else queue[0]
        raw = json.dumps(out).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = _answer


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        Api.calls, Api.plan = [], {}
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name, "MCPFORLAW_BASE_URL": self.url}, clear=False)
        self.env.start()
        os.environ.pop("MCPFORLAW_API_KEY", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class ClientTest(Base):
    def test_every_tool_is_a_method_that_posts_its_arguments(self):
        law = mcpforlaw.Client(api_key="mfl_test")
        for t in TOOLS:
            self.assertTrue(callable(getattr(law, t["name"], None)), t["name"])
            schema = t["input_schema"]
            args = {p: "x" for p in schema.get("required", [])}
            getattr(law, t["name"])(**{mcpforlaw_name(p): v for p, v in args.items()})
            call = Api.calls[-1]
            self.assertEqual((call["method"], call["path"]), ("POST", f"/api/v1/{t['name']}"))
            self.assertEqual(call["body"], args)
            self.assertEqual(call["auth"], "Bearer mfl_test")
            self.assertTrue(call["ua"].startswith("mcpforlaw-py/"))
        self.assertEqual(len(Api.calls), len(TOOLS))

    def test_none_is_left_out_and_reserved_words_map_back(self):
        law = mcpforlaw.Client(api_key="k")
        law.get_text("doc-1", from_=200, len=100)
        self.assertEqual(Api.calls[-1]["body"], {"id": "doc-1", "from": 200, "len": 100})
        law.search("q", limit=3)
        self.assertEqual(Api.calls[-1]["body"], {"q": "q", "limit": 3})

    def test_errors_carry_code_status_and_next_step(self):
        cases = [(400, "bad_arguments"), (402, "paid_plan_required"), (404, "not_found"), (429, "free_limit"), (503, "search_unavailable")]
        law = mcpforlaw.Client(api_key="k")
        for status, code in cases:
            Api.plan["/api/v1/search"] = [(status, {"error": {"code": code, "message": "m", "next_step": "pay", "checkout_tool": "create_checkout_link"}})]
            with self.assertRaises(mcpforlaw.McpForLawError) as cm:
                law.search("q")
            self.assertEqual((cm.exception.status, cm.exception.code, cm.exception.next_step), (status, code, "pay"))

    def test_network_error(self):
        law = mcpforlaw.Client(api_key="k", base_url="http://127.0.0.1:9", timeout=2)
        with self.assertRaises(mcpforlaw.McpForLawError) as cm:
            law.search("q")
        self.assertEqual((cm.exception.status, cm.exception.code), (0, "network_error"))

    def test_tools_needs_no_key(self):
        Api.plan["/api/v1/tools"] = [(200, {"tools": [{"name": "search"}]})]
        self.assertEqual(mcpforlaw.Client(api_key="k").tools(), [{"name": "search"}])
        self.assertIsNone(Api.calls[-1]["auth"])

    def test_key_from_env_then_file(self):
        self.assertIsNone(mcpforlaw.Client().api_key)
        mcpforlaw.save_key("mfl_file")
        self.assertEqual(mcpforlaw.Client().api_key, "mfl_file")
        with mock.patch.dict(os.environ, {"MCPFORLAW_API_KEY": "mfl_env"}):
            self.assertEqual(mcpforlaw.Client().api_key, "mfl_env")

    def test_device_login_polls_until_approved_and_stores_the_key_600(self):
        Api.plan["/api/v1/agent/device"] = [(200, {"device_code": "d", "user_code": "ABCD-EFGH", "verification_uri": "u",
                                                    "verification_uri_complete": "u?code=ABCD-EFGH", "expires_in": 30, "interval": 0})]
        Api.plan["/api/v1/agent/device/token"] = [(400, {"error": "authorization_pending", "error_description": "wait"}),
                                                  (400, {"error": "slow_down", "error_description": "slow"}),
                                                  (200, {"api_key": "mfl_new", "token_type": "api_key"})]
        seen = []
        with mock.patch("time.sleep"):
            key = mcpforlaw.Client().device_login(on_code=seen.append)
        self.assertEqual(key, "mfl_new")
        self.assertEqual(seen[0]["user_code"], "ABCD-EFGH")
        f = mcpforlaw.key_file()
        self.assertEqual(f.read_text().strip(), "mfl_new")
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)

    def test_device_login_denied(self):
        Api.plan["/api/v1/agent/device"] = [(200, {"device_code": "d", "user_code": "X", "verification_uri": "u",
                                                    "verification_uri_complete": "u", "expires_in": 30, "interval": 0})]
        Api.plan["/api/v1/agent/device/token"] = [(400, {"error": "access_denied", "error_description": "no"})]
        with mock.patch("time.sleep"), self.assertRaises(mcpforlaw.McpForLawError) as cm:
            mcpforlaw.Client().device_login()
        self.assertEqual(cm.exception.code, "access_denied")


def mcpforlaw_name(p):
    import keyword
    return p + "_" if keyword.iskeyword(p) else p


class CliTest(Base):
    def run_cli(self, *argv, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin or "")):
            code = mcpforlaw.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_no_key(self):
        code, _, err = self.run_cli("search", "x")
        self.assertEqual(code, 2)
        self.assertIn("mcpforlaw login", err)

    def test_search_prints_hits_and_sends_filters(self):
        os.environ["MCPFORLAW_API_KEY"] = "k"
        Api.plan["/api/v1/search"] = [(200, {"total": 1, "offset": 0, "hits": [{"citation": "8 Del. C. § 141", "title": "Board of directors",
                                                                               "doc_type": "statute", "jurisdiction": "us-delaware", "url_path": "/a/"}]})]
        code, out, _ = self.run_cli("search", "board", "-j", "us-delaware", "-t", "statute", "-n", "3")
        self.assertEqual(code, 0)
        self.assertIn("8 Del. C. § 141", out)
        self.assertIn("https://mcpforlaw.com/a/", out)
        self.assertEqual(Api.calls[-1]["body"], {"q": "board", "filters": {"jurisdiction": ["us-delaware"], "type": ["statute"]}, "limit": 3})

    def test_json_flag_prints_the_raw_answer(self):
        os.environ["MCPFORLAW_API_KEY"] = "k"
        Api.plan["/api/v1/resolve_citation"] = [(200, {"matches": []})]
        code, out, _ = self.run_cli("--json", "cite", "8 Del. C. § 141")
        self.assertEqual((code, json.loads(out)), (0, {"matches": []}))

    def test_verify_reads_stdin(self):
        os.environ["MCPFORLAW_API_KEY"] = "k"
        self.run_cli("verify", "-", stdin="See 8 Del. C. § 141.")
        self.assertEqual(Api.calls[-1]["body"], {"text": "See 8 Del. C. § 141."})

    def test_verify_prints_one_line_per_citation(self):
        os.environ["MCPFORLAW_API_KEY"] = "k"
        Api.plan["/api/v1/verify_citations"] = [(200, {"found": 1, "not_found": 1, "wrong": 0, "citations": [
            {"text": "8 Del. C. § 141(a)", "verdict": "found", "document": {"citation": "8 Del. C. § 141"}},
            {"text": "999 F.3d 99999", "verdict": "not_found", "document": None}]})]
        code, out, _ = self.run_cli("verify", "-", stdin="x")
        self.assertEqual(code, 0)
        self.assertIn("ok     8 Del. C. § 141(a)  ->  8 Del. C. § 141", out)
        self.assertIn("miss   999 F.3d 99999", out)
        self.assertIn("1 found, 1 not found, 0 wrong", out)

    def test_call_and_exit_codes(self):
        os.environ["MCPFORLAW_API_KEY"] = "k"
        self.assertEqual(self.run_cli("call", "get_section", "not json")[0], 2)
        self.assertEqual(self.run_cli("call", "get_section", "[1]")[0], 2)
        self.assertEqual(self.run_cli("call", "get_section", '{"citation": "15 U.S.C. § 78j"}')[0], 0)
        Api.plan["/api/v1/search"] = [(429, {"error": {"code": "free_limit", "message": "m", "next_step": "upgrade"}})]
        code, _, err = self.run_cli("search", "x")
        self.assertEqual(code, 2)
        self.assertIn("next step: upgrade", err)
        Api.plan["/api/v1/search"] = [(503, {"error": {"code": "search_unavailable", "message": "m"}})]
        self.assertEqual(self.run_cli("search", "x")[0], 1)


class GenTest(unittest.TestCase):
    def test_generated_methods_are_up_to_date(self):
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "gen.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
