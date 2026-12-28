import importlib.util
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
            (urllib.error.HTTPError("secret", 503, "secret", {}, None), "HTTP status 503"),
            (urllib.error.URLError("secret"), "transport unavailable"),
            (ValueError("secret"), "invalid protocol response"),
        ]
        for error, expected in cases:
            with patch.object(probe, "probe", side_effect=error), patch.object(probe.sys, "argv", ["probe", "fixture"]):
                with self.assertRaises(SystemExit) as result:
                    probe.main()
                self.assertIn(expected, str(result.exception))
                self.assertNotIn("secret", str(result.exception))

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
