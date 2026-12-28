import contextlib
import hashlib
import http.server
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from artifact_test_support import fixture_resume, tls_server
def load(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).resolve().parents[1]/"oneclick"/(name+".py"))
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m
r=load("artifact-resume")
c=load("artifact-cache")
class Response(io.BytesIO):
    def __init__(self,data,status,headers):
        super().__init__(data)
        self.status=status
        self.headers=headers
class ResumeTests(unittest.TestCase):
    def test_interruption_and_resume(self):
        data=b"abcdef"
        a=dict(url="https://example.invalid/a",sha256=hashlib.sha256(data).hexdigest(),size=6)
        class Opener:
            def open(self,request,timeout):
                if request.get_header("Range"):
                    return Response(b"def",206,{"Content-Range":"bytes 3-5/6"})
                return Response(b"abc",200,{})
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError,"Truncated"):
                fixture_resume(r, root,a,Opener(),c)
            fd,hit=fixture_resume(r, root,a,Opener(),c)
            with os.fdopen(fd,"rb") as f:self.assertEqual(f.read(),data)
    def test_invalid_range(self):
        data=b"abcdef"
        a=dict(url="https://example.invalid/a",sha256=hashlib.sha256(data).hexdigest(),size=6)
        class Opener:
            def open(self,request,timeout):
                return Response(b"def",206,{"Content-Range":"bytes 2-4/6"})
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/(".partial-"+a["sha256"])
            p.write_bytes(b"abc")
            p.chmod(0o600)
            with self.assertRaisesRegex(ValueError,"Content-Range"):
                fixture_resume(r, root,a,Opener(),c)
            self.assertEqual(p.read_bytes(),b"abc")

    def test_late_payload_and_eof_never_publish(self):
        from unittest.mock import patch
        data = b"abcdef"
        artifact = dict(url="https://example.invalid/a",
                        sha256=hashlib.sha256(data).hexdigest(), size=len(data))
        for late_read in (1, 2):
            with self.subTest(late_read=late_read), tempfile.TemporaryDirectory() as root:
                clock = [0.0]
                class LateResponse(Response):
                    calls = 0
                    def read(self, size=-1):
                        self.calls += 1
                        result = super().read(size)
                        if self.calls == late_read:
                            clock[0] = 2.0
                        return result
                class Opener:
                    def open(self, request, timeout):
                        return LateResponse(data, 200, {})
                with patch.object(r.time, "monotonic", side_effect=lambda: clock[0]), patch.object(c, "acquire") as acquire:
                    with self.assertRaisesRegex(TimeoutError, "Transfer deadline"):
                        fixture_resume(r, root, artifact, Opener(), c, timeout=1)
                    acquire.assert_not_called()

    def test_loopback_slow_drip_hits_deadline_and_retries(self):
        data = b"abcdefghijkl"
        artifact = dict(url="https://example.invalid/a",
                        sha256=hashlib.sha256(data).hexdigest(), size=len(data))
        release = threading.Event()
        dripping = threading.Event()
        class SlowDripHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                if not dripping.is_set():
                    dripping.set()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    for value in data:
                        try:
                            self.wfile.write(bytes([value]))
                            self.wfile.flush()
                        except OSError:
                            return
                        if release.wait(0.15):
                            return
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                self.wfile.flush()
        with tls_server(SlowDripHandler) as port:
            try:
                with tempfile.TemporaryDirectory() as root:
                    artifact = dict(artifact, url=f"https://127.0.0.1:{port}/a")
                    started = time.monotonic()
                    with self.assertRaisesRegex(TimeoutError, "Transfer deadline"):
                        r.resume(root, artifact, None, c, timeout=0.5)
                    elapsed = time.monotonic() - started
                    self.assertLess(elapsed, 3.0)
                    self.assertGreaterEqual(elapsed, 0.3)
                    partial = Path(root) / (".partial-" + artifact["sha256"])
                    self.assertEqual(partial.read_bytes(), b"")
                    self.assertFalse((Path(root) / artifact["sha256"]).exists())
                    fd, hit, received = r.resume(root, artifact, None, c, timeout=2, metrics=True)
                    with os.fdopen(fd, "rb") as stream:
                        self.assertEqual(stream.read(), data)
                    self.assertFalse(hit)
                    self.assertEqual(received, len(data))
                    self.assertEqual((Path(root) / artifact["sha256"]).read_bytes(), data)
            finally:
                release.set()

    def test_loopback_stalled_headers_deadline(self):
        data = b"abcdef"
        artifact = dict(url="https://example.invalid/a",
                        sha256=hashlib.sha256(data).hexdigest(), size=len(data))
        release = threading.Event()
        class StallHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                release.wait(5)
        with tls_server(StallHandler) as port:
            try:
                with tempfile.TemporaryDirectory() as root:
                    started = time.monotonic()
                    with self.assertRaisesRegex(TimeoutError, "Transfer deadline"):
                        r.resume(root, dict(artifact, url=f"https://127.0.0.1:{port}/a"), None, c, timeout=0.4)
                    self.assertLess(time.monotonic() - started, 3.0)
                    partial = Path(root) / (".partial-" + artifact["sha256"])
                    self.assertEqual(partial.read_bytes(), b"")
                    self.assertFalse((Path(root) / artifact["sha256"]).exists())
            finally:
                release.set()

    def test_loopback_incomplete_response_never_publishes(self):
        data = b"abcdef"
        artifact = dict(url="https://example.invalid/a",
                        sha256=hashlib.sha256(data).hexdigest(), size=len(data))
        class IncompleteHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data[:3])
                self.wfile.flush()
                self.close_connection = True
        with tls_server(IncompleteHandler) as port:
            with tempfile.TemporaryDirectory() as root:
                with self.assertRaisesRegex(ValueError, "Truncated"):
                    r.resume(root, dict(artifact, url=f"https://127.0.0.1:{port}/a"), None, c, timeout=5)
                partial = Path(root) / (".partial-" + artifact["sha256"])
                self.assertEqual(partial.read_bytes(), data[:3])
                self.assertFalse((Path(root) / artifact["sha256"]).exists())
