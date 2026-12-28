"""Real local TLS network regressions for terminable artifact transfer workers."""
import hashlib
import fcntl
import json
import importlib.util
import os
from pathlib import Path
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).resolve().parents[1] / "oneclick" / (name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


d = load("artifact-download")
r = load("artifact-resume")
c = load("artifact-cache")


def make_certificate(root):
    key = root / "key.pem"
    cert = root / "cert.pem"
    subprocess.run(
        [
            "/usr/bin/openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


class TinyTLSServer:
    def __init__(self, cert, key, data, mode):
        self.data = data
        self.mode = mode
        self.stop_event = threading.Event()
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.listener.settimeout(0.1)
        self.port = self.listener.getsockname()[1]
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(str(cert), str(key))
        self.connections = []
        self.threads = []
        self.requests = []
        self.request_lock = threading.Lock()
        self.accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.accept_thread.start()

    def _accept_loop(self):
        while not self.stop_event.is_set():
            try:
                raw, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            thread = threading.Thread(target=self._handle, args=(raw,), daemon=True)
            thread.start()
            self.threads.append(thread)

    def _handle(self, raw):
        conn = None
        try:
            conn = self.context.wrap_socket(raw, server_side=True)
            self.connections.append(conn)
            request = b""
            while b"\r\n\r\n" not in request and len(request) < 65536:
                block = conn.recv(4096)
                if not block:
                    return
                request += block
            lines = request.split(b"\r\n")
            range_value = None
            if_range = None
            for line in lines[1:]:
                if line.lower().startswith(b"range:"):
                    range_value = line.split(b":", 1)[1].strip().decode()
                elif line.lower().startswith(b"if-range:"):
                    if_range = line.split(b":", 1)[1].strip().decode()
            with self.request_lock:
                self.requests.append((range_value, if_range))
                attempt = len(self.requests)
            if self.mode in ("validator_partial","validator_weak"):
                tag = b'W/"old"' if self.mode == "validator_weak" else b'"old"'
                conn.sendall(b'HTTP/1.1 200 OK\r\nETag: '+tag+b'\r\nConnection: close\r\n\r\n' + self.data[:3])
                return
            if self.mode == "validator_changed":
                conn.sendall((f'HTTP/1.1 206 Partial Content\r\nContent-Range: bytes 3-{len(self.data)-1}/{len(self.data)}\r\nETag: "new"\r\nContent-Length: {len(self.data)-3}\r\nConnection: close\r\n\r\n').encode()+self.data[3:])
                return
            if self.mode == "validator_restart":
                conn.sendall((f'HTTP/1.1 200 OK\r\nETag: "new"\r\nContent-Length: {len(self.data)}\r\nConnection: close\r\n\r\n').encode()+self.data)
                return
            if self.mode == "corrupt_then_stall":
                if attempt == 1:
                    self.stop_event.wait(0.35)
                    conn.sendall((f'HTTP/1.1 200 OK\r\nContent-Length: {len(self.data)}\r\nConnection: close\r\n\r\n').encode()+b'X'*len(self.data))
                else:
                    self.stop_event.wait(10)
                return
            if self.mode == "stall_first" and range_value is None:
                prefix = self.data[: 1024 * 1024]
                headers = (
                    "HTTP/1.1 200 OK\r\n"
                    f"Content-Length: {len(self.data)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode()
                conn.sendall(headers + prefix)
                self.stop_event.wait(10)
                return
            if self.mode == "late_eof":
                conn.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + self.data)
                self.stop_event.wait(10)
                return
            if self.mode == "drip":
                headers = (
                    "HTTP/1.1 200 OK\r\n"
                    f"Content-Length: {len(self.data)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode()
                conn.sendall(headers)
                for index in range(len(self.data)):
                    if self.stop_event.wait(0.12):
                        break
                    conn.sendall(self.data[index : index + 1])
                return
            if range_value:
                start = int(range_value.split("=", 1)[1].split("-", 1)[0])
                body = self.data[start:]
                headers = (
                    "HTTP/1.1 206 Partial Content\r\n"
                    f"Content-Range: bytes {start}-{len(self.data) - 1}/{len(self.data)}\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode()
                conn.sendall(headers + body)
                return
            headers = (
                "HTTP/1.1 200 OK\r\n"
                f"Content-Length: {len(self.data)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode()
            conn.sendall(headers + self.data)
        except (OSError, ssl.SSLError):
            pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
            try:
                raw.close()
            except OSError:
                pass

    def close(self):
        self.stop_event.set()
        try:
            self.listener.close()
        except OSError:
            pass
        for conn in list(self.connections):
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        self.accept_thread.join(timeout=2)
        for thread in self.threads:
            thread.join(timeout=2)


def artifact_for(url, data):
    return {
        "name": "payload",
        "url": url,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def wait_reaped(proc):
    if proc.returncode is None:
        raise AssertionError("worker process was not reaped")
    with unittest.TestCase().assertRaises(ChildProcessError):
        os.waitpid(proc.pid, os.WNOHANG)


class NetworkResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cache_dir = self.root / "cache"
        self.cache_dir.mkdir(mode=0o700)
        self.cert, self.key = make_certificate(self.root)
        self.previous_cert = os.environ.get("SSL_CERT_FILE")
        os.environ["SSL_CERT_FILE"] = str(self.cert)

    def tearDown(self):
        if self.previous_cert is None:
            os.environ.pop("SSL_CERT_FILE", None)
        else:
            os.environ["SSL_CERT_FILE"] = self.previous_cert
        self.temp.cleanup()

    def test_stalled_network_hard_deadline_reaps_worker_and_resumes_durable_partial(self):
        data = b"A" * (1024 * 1024) + b"resume-tail-16!!"
        server = TinyTLSServer(self.cert, self.key, data, "stall_first")
        try:
            artifact = artifact_for(f"https://127.0.0.1:{server.port}/a", data)
            spawned = []
            original_popen = subprocess.Popen

            def tracking_popen(*args, **kwargs):
                proc = original_popen(*args, **kwargs)
                spawned.append(proc)
                return proc

            started = time.monotonic()
            with patch.object(r.subprocess, "Popen", side_effect=tracking_popen):
                with self.assertRaisesRegex(TimeoutError, "Transfer deadline"):
                    d.acquire_all(
                        self.cache_dir,
                        {"artifacts": [artifact]},
                        workers=1,
                        timeout=1.0,
                    )
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 4.0)
            self.assertGreaterEqual(elapsed, 0.5)
            self.assertEqual(len(spawned), 1)
            wait_reaped(spawned[0])
            partial = self.cache_dir / (".partial-" + artifact["sha256"])
            self.assertTrue(partial.exists())
            self.assertEqual(partial.stat().st_size, 1024 * 1024)
            self.assertEqual(partial.read_bytes(), data[: 1024 * 1024])
            self.assertFalse((self.cache_dir / artifact["sha256"]).exists())

            recovered = d.acquire_all(
                self.cache_dir,
                {"artifacts": [artifact]},
                workers=1,
                timeout=10,
            )
            self.assertEqual(recovered[0]["bytes_received"], len(data) - 1024 * 1024)
            published = self.cache_dir / artifact["sha256"]
            self.assertEqual(published.read_bytes(), data)
            self.assertEqual(published.stat().st_mode & 0o777, 0o400)
        finally:
            server.close()

    def test_slow_drip_hits_monotonic_deadline_not_socket_timeout(self):
        data = b"drip-payload-data"
        server = TinyTLSServer(self.cert, self.key, data, "drip")
        try:
            artifact = artifact_for(f"https://127.0.0.1:{server.port}/a", data)
            spawned = []
            original_popen = subprocess.Popen

            def tracking_popen(*args, **kwargs):
                proc = original_popen(*args, **kwargs)
                spawned.append(proc)
                return proc

            started = time.monotonic()
            with patch.object(r.subprocess, "Popen", side_effect=tracking_popen):
                with self.assertRaisesRegex(TimeoutError, "Transfer deadline"):
                    d.acquire_all(
                        self.cache_dir,
                        {"artifacts": [artifact]},
                        workers=1,
                        timeout=0.55,
                    )
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 0.55 + 2.5)
            self.assertGreaterEqual(elapsed, 0.4)
            self.assertEqual(len(spawned), 1)
            wait_reaped(spawned[0])
            self.assertFalse((self.cache_dir / artifact["sha256"]).exists())
            # A drip would need 1.8s at 0.12s/byte, so the hard deadline stopped it.
            server.mode = "range"
            recovered = d.acquire_all(
                self.cache_dir,
                {"artifacts": [artifact]},
                workers=1,
                timeout=10,
            )
            self.assertEqual(recovered[0]["bytes_received"], len(data))
            self.assertEqual(
                (self.cache_dir / artifact["sha256"]).read_bytes(), data
            )
        finally:
            server.close()

    def test_oversized_network_payload_never_publishes(self):
        data = b"abcdef"
        expected = b"abc"
        server = TinyTLSServer(self.cert, self.key, data, "normal")
        try:
            artifact = {
                "name": "payload",
                "url": f"https://127.0.0.1:{server.port}/a",
                "size": len(expected),
                "sha256": hashlib.sha256(expected).hexdigest(),
            }
            with self.assertRaisesRegex(ValueError, "Oversized response"):
                d.acquire_all(
                    self.cache_dir,
                    {"artifacts": [artifact]},
                    workers=1,
                    timeout=10,
                )
            self.assertFalse((self.cache_dir / artifact["sha256"]).exists())
        finally:
            server.close()

    def test_parent_sigkill_stops_worker_and_releases_partial_lock(self):
        data = b"A" * (1024 * 1024) + b"tail"
        server = TinyTLSServer(self.cert, self.key, data, "stall_first")
        artifact = artifact_for(f"https://127.0.0.1:{server.port}/a", data)
        partial = self.cache_dir / (".partial-" + artifact["sha256"])
        program = """
import importlib.util,json,sys,os
from pathlib import Path
def load(name):
    spec=importlib.util.spec_from_file_location(name,Path(sys.argv[1])/(name+".py"))
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
r=load("artifact-resume");c=load("artifact-cache")
fd,_=r.resume(sys.argv[2],json.loads(sys.argv[3]),None,c,timeout=30)
os.close(fd)
"""
        parent = subprocess.Popen([sys.executable, "-c", program,
                                   str(Path(r.__file__).parent), str(self.cache_dir),
                                   json.dumps(artifact)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        worker = None
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if parent.poll() is not None:
                    self.fail("transfer parent exited before interruption")
                children = Path(f"/proc/{parent.pid}/task/{parent.pid}/children").read_text().split()
                if children and partial.exists() and partial.stat().st_size >= 1024 * 1024:
                    worker = int(children[0])
                    self.assertIn(b"--transfer-worker", Path(f"/proc/{worker}/cmdline").read_bytes())
                    break
                time.sleep(0.02)
            self.assertIsNotNone(worker, "worker did not reach partial publication")
            with partial.open("r+b") as stream:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            parent.kill()
            self.assertEqual(parent.wait(timeout=3), -signal.SIGKILL)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                try:
                    state = Path(f"/proc/{worker}/stat").read_text().split(") ", 1)[1][0]
                except FileNotFoundError:
                    break
                if state == "Z":
                    break
                time.sleep(0.02)
            else:
                self.fail("transfer worker remained active after parent SIGKILL")
            with partial.open("r+b") as stream:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertEqual(stream.read(), data[:1024 * 1024])
            self.assertFalse((self.cache_dir / artifact["sha256"]).exists())
            result = d.acquire_all(self.cache_dir, {"artifacts": [artifact]}, workers=1, timeout=5)
            self.assertEqual(result[0]["bytes_received"], len(data) - 1024 * 1024)
            self.assertEqual((self.cache_dir / artifact["sha256"]).read_bytes(), data)
        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait(timeout=3)
            server.close()

    def test_tls_hostname_mismatch_fails_closed(self):
        data = b"untrusted"
        server = TinyTLSServer(self.cert, self.key, data, "normal")
        try:
            artifact = artifact_for(f"https://localhost:{server.port}/a", data)
            with self.assertRaises(Exception) as exc:
                d.acquire_all(self.cache_dir, {"artifacts": [artifact]}, workers=1, timeout=5)
            self.assertIn("CERTIFICATE_VERIFY_FAILED", str(exc.exception))
            self.assertFalse((self.cache_dir / artifact["sha256"]).exists())
        finally:
            server.close()

    def test_complete_partial_requires_new_successful_eof_after_interruption(self):
        data = b"complete-but-no-eof"
        first = TinyTLSServer(self.cert, self.key, data, "late_eof")
        second = TinyTLSServer(self.cert, self.key, data, "late_eof")
        try:
            artifact = artifact_for(f"https://127.0.0.1:{first.port}/a", data)
            # This regression needs the worker to receive every byte before the
            # server deliberately withholds EOF for 10 seconds. Allow startup
            # and TLS handshake margin under concurrent qualification load.
            with self.assertRaisesRegex(TimeoutError, "Transfer deadline"):
                d.acquire_all(self.cache_dir, {"artifacts": [artifact]}, workers=1, timeout=2)
            self.assertTrue(first.requests)
            partial = self.cache_dir / (".partial-" + artifact["sha256"])
            self.assertEqual(partial.read_bytes(), data)
            self.assertFalse((self.cache_dir / artifact["sha256"]).exists())
            artifact["url"] = f"https://127.0.0.1:{second.port}/a"
            with self.assertRaisesRegex(TimeoutError, "Transfer deadline"):
                d.acquire_all(self.cache_dir, {"artifacts": [artifact]}, workers=1, timeout=2)
            self.assertTrue(second.requests)
            self.assertFalse((self.cache_dir / artifact["sha256"]).exists())
            second.mode = "normal"
            result = d.acquire_all(self.cache_dir, {"artifacts": [artifact]}, workers=1, timeout=5)
            self.assertEqual(result[0]["bytes_received"], len(data))
            self.assertEqual((self.cache_dir / artifact["sha256"]).read_bytes(), data)
        finally:
            first.close()
            second.close()

    def test_distinct_artifact_batches_cannot_bypass_cache_reservation(self):
        # A separate process acquires the directory lease while the first
        # batch would otherwise reserve the same free space independently.
        program = "import os,fcntl,time,sys; fd=os.open(sys.argv[1],os.O_DIRECTORY); fcntl.flock(fd,fcntl.LOCK_EX); print('ready',flush=True); time.sleep(15)"
        holder = subprocess.Popen([sys.executable, "-c", program, str(self.cache_dir)],
                                  stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "ready")
            artifact = artifact_for("https://example.invalid/unused", b"second")
            started = time.monotonic()
            with self.assertRaisesRegex(ValueError, "reservation is locked"):
                d.acquire_all(self.cache_dir, {"artifacts": [artifact]}, workers=1, timeout=5)
            self.assertLess(time.monotonic()-started, 1.0)
            self.assertEqual(list(self.cache_dir.iterdir()), [])
        finally:
            holder.terminate()
            holder.wait(timeout=3)
            holder.stdout.close()

    def test_real_tls_etag_mismatch_preserves_partial_and_if_range_restarts(self):
        data=b"abcdef"
        server=TinyTLSServer(self.cert,self.key,data,"validator_partial")
        try:
            artifact=artifact_for(f"https://127.0.0.1:{server.port}/a",data)
            with self.assertRaisesRegex(ValueError,"Truncated"):
                d.acquire_all(self.cache_dir,{"artifacts":[artifact]},workers=1,timeout=5)
            partial=self.cache_dir/(".partial-"+artifact["sha256"])
            self.assertEqual(partial.read_bytes(),data[:3])
            server.mode="validator_changed"
            with self.assertRaisesRegex(ValueError,"ETag changed"):
                d.acquire_all(self.cache_dir,{"artifacts":[artifact]},workers=1,timeout=5)
            self.assertEqual(server.requests[-1],("bytes=3-",'"old"'))
            self.assertEqual(partial.read_bytes(),data[:3])
            server.mode="validator_restart"
            result=d.acquire_all(self.cache_dir,{"artifacts":[artifact]},workers=1,timeout=5)
            self.assertEqual(server.requests[-1],("bytes=3-",'"old"'))
            self.assertEqual(result[0]["bytes_received"],len(data))
            self.assertEqual((self.cache_dir/artifact["sha256"]).read_bytes(),data)
        finally:
            server.close()

    def test_weak_tls_etag_never_becomes_if_range_validator(self):
        data=b"abcdef"
        server=TinyTLSServer(self.cert,self.key,data,"validator_weak")
        try:
            artifact=artifact_for(f"https://127.0.0.1:{server.port}/a",data)
            with self.assertRaisesRegex(ValueError,"Truncated"):
                d.acquire_all(self.cache_dir,{"artifacts":[artifact]},workers=1,timeout=5)
            meta=self.cache_dir/(".partial-"+artifact["sha256"]+".etag")
            self.assertEqual(meta.read_bytes(),b"")
            server.mode="normal"
            d.acquire_all(self.cache_dir,{"artifacts":[artifact]},workers=1,timeout=5)
            self.assertEqual(server.requests[-1],("bytes=3-",None))
            self.assertEqual((self.cache_dir/artifact["sha256"]).read_bytes(),data)
        finally:
            server.close()

    def test_corrupt_retry_uses_one_deadline(self):
        data=b"abcdef"
        server=TinyTLSServer(self.cert,self.key,data,"corrupt_then_stall")
        try:
            artifact=artifact_for(f"https://127.0.0.1:{server.port}/a",data)
            # Give two genuine TLS handshakes and durable partial-reset fsyncs
            # room even on a cold rotational disk. Prove the invariant directly:
            # the second worker must receive the identical monotonic deadline,
            # not a renewed budget. The production timeout is unchanged.
            deadlines=[]
            actual_worker=d.resume._run_subprocess_worker
            def observe_worker(fd, artifact, offset, size, deadline, *args, **kwargs):
                deadlines.append(deadline)
                return actual_worker(fd, artifact, offset, size, deadline, *args, **kwargs)
            started=time.monotonic()
            with patch.object(d.resume,"_run_subprocess_worker",side_effect=observe_worker):
                with self.assertRaisesRegex(TimeoutError,"Transfer deadline"):
                    d.acquire_all(self.cache_dir,{"artifacts":[artifact]},workers=1,timeout=3.0)
            elapsed=time.monotonic()-started
            self.assertEqual(len(server.requests),2)
            self.assertEqual(len(deadlines),2)
            self.assertEqual(deadlines[0],deadlines[1])
            self.assertLess(elapsed,4.0)
            self.assertGreaterEqual(elapsed,2.7)
            self.assertFalse((self.cache_dir/artifact["sha256"]).exists())
        finally:
            server.close()

    def test_worker_cleanup_escalates_to_sigkill_and_reaps(self):
        child = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import signal,sys,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('ready', flush=True); time.sleep(30)",
            ],
            stdout=subprocess.PIPE,
            start_new_session=True,
            text=True,
        )
        self.assertEqual(child.stdout.readline().strip(), "ready")
        child.stdout.close()
        started = time.monotonic()
        r._terminate_worker(child)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 5.0)
        self.assertEqual(child.returncode, -signal.SIGKILL)
        wait_reaped(child)


if __name__ == "__main__":
    unittest.main()
