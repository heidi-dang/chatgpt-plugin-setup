import importlib.util
import contextlib
import io
import subprocess
import time
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("probe", Path(__file__).resolve().parents[1] / "oneclick/probe-mcp.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
orch_spec = importlib.util.spec_from_file_location("readiness_orchestrator", Path(__file__).resolve().parents[1] / "oneclick/development-orchestrator.py")
orch = importlib.util.module_from_spec(orch_spec)
orch_spec.loader.exec_module(orch)


class Handler(BaseHTTPRequestHandler):
    mode = "normal"

    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.mode == "redirect":
            self.send_response(307)
            self.send_header("Location", "http://127.0.0.1:1/")
            self.end_headers()
            return
        if self.headers.get("Authorization") != "Bearer " + "a" * 64 and self.mode != "open":
            self.send_response(401)
            self.end_headers()
            return
        method = payload["method"]
        result = {"protocolVersion": "2025-03-26"} if method == "initialize" else {"tools": [{"name": "status"}]}
        self.send_response(202 if "id" not in payload else 200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if "id" in payload:
            self.wfile.write(json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": result}).encode())


class ProbeTests(unittest.TestCase):
    def test_sanitized_diagnostics(self):
        import urllib.error
        cases = [
            (urllib.error.HTTPError("secret", 503, "secret", {}, None), "HTTP status 503", 75),
            (urllib.error.HTTPError("secret", 401, "secret", {}, None), "HTTP status 401", 65),
            (urllib.error.URLError("secret"), "transport unavailable", 75),
            (ValueError("secret"), "invalid protocol response", 65),
        ]
        for error, expected, code in cases:
            diagnostic = io.StringIO()
            with patch.object(probe, "probe", side_effect=error), patch.object(probe.sys, "argv", ["probe", "fixture"]), contextlib.redirect_stderr(diagnostic):
                with self.assertRaises(SystemExit) as result:
                    probe.main()
                self.assertEqual(result.exception.code, code)
                self.assertIn(expected, diagnostic.getvalue())
                self.assertNotIn("secret", diagnostic.getvalue())

    def test_actual_delayed_loopback_readiness(self):
        server = HTTPServer(("127.0.0.1", 0), Handler, bind_and_activate=False)
        server.server_bind()
        Handler.mode = "normal"
        def delayed():
            time.sleep(0.45)
            server.server_activate()
            server.serve_forever()
        thread = threading.Thread(target=delayed, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                env = Path(tmp) / "mcp.env"
                env.write_text(f"HOST=127.0.0.1\nPORT={server.server_port}\nMCP_ACCESS_TOKEN=" + "a" * 64 + "\n")
                orch.wait_for_mcp_readiness(Path(spec.origin), env, timeout=5, retry_interval=0.1)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_stalled_actual_socket_obeys_outer_deadline(self):
        import socket
        with socket.socket() as stalled, tempfile.TemporaryDirectory() as tmp:
            stalled.bind(("127.0.0.1", 0))
            stalled.listen(5)
            env = Path(tmp) / "mcp.env"
            env.write_text(f"HOST=127.0.0.1\nPORT={stalled.getsockname()[1]}\nMCP_ACCESS_TOKEN=" + "a" * 64 + "\n")
            started = time.monotonic()
            with self.assertRaisesRegex(orch.OrchestrationError, "Timed out"):
                orch.wait_for_mcp_readiness(Path(spec.origin), env, timeout=0.35, retry_interval=0.1)
            self.assertLess(time.monotonic() - started, 1.5)

    def test_hard_auth_failure_does_not_retry(self):
        result = subprocess.CompletedProcess([], 65, "", "MCP readiness failed: HTTP status 401")
        with patch.object(orch.subprocess, "run", return_value=result) as run:
            with self.assertRaisesRegex(orch.OrchestrationError, "authenticated MCP"):
                orch.wait_for_mcp_readiness(Path(spec.origin), Path("fixture"), timeout=5, retry_interval=0.1)
            self.assertEqual(run.call_count, 1)

    def test_protocol_and_fail_closed(self):
        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        original = probe.urllib.request.Request
        def local_request(url, *args, **kwargs):
            return original(url.replace(":8787/", f":{server.server_port}/"), *args, **kwargs)
        try:
            with tempfile.TemporaryDirectory() as tmp, patch.object(probe.urllib.request, "Request", local_request):
                env = Path(tmp) / "mcp.env"
                env.write_text("HOST=127.0.0.1\nPORT=8787\nMCP_ACCESS_TOKEN=" + "a" * 64 + "\n")
                Handler.mode = "normal"
                probe.probe(env)
                Handler.mode = "open"
                with self.assertRaisesRegex(ValueError, "Unauthenticated"):
                    probe.probe(env)
                Handler.mode = "redirect"
                with self.assertRaisesRegex(ValueError, "redirect"):
                    probe.probe(env)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
