"""Qualify a same-schema generation transaction in private fixtures."""
import importlib.util
from pathlib import Path
import tempfile
import json
import os
import unittest

path = Path(__file__).resolve().parents[1] / "oneclick/release-generation-transaction.py"
spec = importlib.util.spec_from_file_location("generation", path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

OLD = {"release": "/opt/cptr/releases/old", "artifact_digest": "a"*64, "schema": "0046"}
NEW = {"release": "/opt/cptr/releases/new", "artifact_digest": "b"*64, "schema": "0046"}
BACKUP = "c"*64

class Crash(BaseException):
    pass

class Adapter:
    def __init__(self):
        self.current = "old"
        self.snapshot_valid = True
        self.fail_new = False
        self.operations = []
    def validate_inputs(self, old, new):
        assert old == OLD and new == NEW
    def current_generation(self):
        return self.current
    def snapshot(self):
        self.operations.append("snapshot")
        return BACKUP
    def verify_snapshot(self, digest):
        if not self.snapshot_valid or digest != BACKUP:
            raise ValueError("snapshot invalid")
    def activate(self, label):
        self.operations.append("activate:"+label)
        self.current = label
    def verify(self, label):
        if self.current != label or (label == "new" and self.fail_new):
            raise ValueError("readiness failed")

class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.adapter = Adapter()

    def tx(self, fault=lambda _: None, old=OLD, new=NEW):
        return m.Transaction(self.state, old, new, self.adapter, fault=fault)

    def test_upgrade_verify_and_explicit_rollback(self):
        tx = self.tx()
        self.assertEqual(tx.run("fresh"), "committed")
        self.assertEqual(tx.run("verify"), "committed")
        self.assertEqual(tx.run("resume"), "committed")
        self.assertEqual(self.adapter.operations, ["snapshot", "activate:new"])
        self.assertEqual(tx.run("rollback"), "rolled-back")
        self.assertEqual(tx.run("resume"), "rolled-back")
        self.assertEqual(self.adapter.current, "old")
        self.assertEqual(self.adapter.operations[-1], "activate:old")

    def test_failed_candidate_readiness_restores_old(self):
        self.adapter.fail_new = True
        with self.assertRaisesRegex(m.GenerationError, "candidate"):
            self.tx().run("fresh")
        self.assertEqual(self.tx().run("status"), "rolled-back")
        self.assertEqual(self.adapter.current, "old")

    def test_interruption_at_each_durable_boundary_recovers(self):
        for phase in ("preparing", "prepared", "switching", "activated:new", "committed"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as directory:
                self.state = Path(directory)
                self.adapter = Adapter()
                def fault(point):
                    if point == phase: raise Crash()
                with self.assertRaises(Crash):
                    self.tx(fault).run("fresh")
                self.assertEqual(self.tx().run("resume"), "committed")
                self.assertEqual(self.adapter.current, "new")

    def test_rollback_interruption_resumes_old(self):
        self.tx().run("fresh")
        def fault(point):
            if point == "activated:old": raise Crash()
        with self.assertRaises(Crash):
            self.tx(fault).run("rollback")
        self.assertEqual(self.tx().run("resume"), "rolled-back")
        self.assertEqual(self.adapter.current, "old")

    def test_schema_change_or_digest_alteration_rejected(self):
        with self.assertRaises(m.GenerationError):
            self.tx(new=dict(NEW, schema="0047"))
        self.tx().run("fresh")
        with self.assertRaises(m.GenerationError):
            self.tx(new=dict(NEW, artifact_digest="d"*64)).run("resume")
        self.assertEqual(self.adapter.current, "new")

    def test_foreign_generation_and_invalid_backup_fail_closed(self):
        self.adapter.current = "foreign"
        with self.assertRaises(m.GenerationError):
            self.tx().run("fresh")
        self.assertEqual(self.adapter.operations, [])
        self.adapter.current = "old"
        self.tx().run("fresh")
        self.adapter.snapshot_valid = False
        with self.assertRaises((m.GenerationError, ValueError)):
            self.tx().run("rollback")
        self.assertEqual(self.adapter.current, "new")

    def test_tampered_journal_and_symlink_rejected(self):
        self.tx().run("fresh")
        p = self.state/"generation.json"
        doc = json.loads(p.read_text()); doc["phase"] = "impossible"
        p.write_text(json.dumps(doc))
        with self.assertRaises(m.GenerationError):
            self.tx().run("resume")
        p.unlink()
        p.symlink_to(self.state/"nonexistent")
        with self.assertRaises((m.GenerationError,OSError)):
            self.tx().run("resume")

class RealGenerationFixture(unittest.TestCase):
    """Switch and rollback actual loopback subprocesses using one fixture DB."""
    def test_actual_same_schema_processes_and_snapshot(self):
        import hashlib
        import select
        import sqlite3
        import subprocess
        import sys
        import time
        import urllib.request
        script = """
import sys, sqlite3, json
from http.server import HTTPServer, BaseHTTPRequestHandler
database, label = sys.argv[1:]
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        with sqlite3.connect(database) as c:
            schema = c.execute("select rev from version").fetchone()[0]
            payload = c.execute("select value from datum").fetchone()[0]
        body = json.dumps(dict(generation=label, schema=schema, payload=payload)).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args): pass
server = HTTPServer(("127.0.0.1",0),Handler)
print(server.server_address[1],flush=True)
server.serve_forever()
"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root/"state"; state.mkdir(mode=0o700)
            data = root/"fixture.sqlite"; backup = root/"backup.sqlite"
            with sqlite3.connect(data) as db:
                db.execute("create table version(rev text)")
                db.execute("insert into version values ('0046')")
                db.execute("create table datum(value text)")
                db.execute("insert into datum values ('preserve')")
            class ProcessAdapter:
                def __init__(self):
                    self.process = None
                    self.label = "transition"
                    self.port = None
                def close(self):
                    if self.process is not None:
                        if self.process.poll() is None:
                            self.process.terminate()
                            try: self.process.wait(timeout=3)
                            except subprocess.TimeoutExpired:
                                self.process.kill(); self.process.wait(timeout=3)
                        self.process.stdout.close()
                        self.process = None
                def validate_inputs(self, old, new):
                    with sqlite3.connect(data) as db:
                        rev = db.execute("select rev from version").fetchone()[0]
                    if old["schema"] != rev or new["schema"] != rev:
                        raise ValueError("schema mismatch")
                def current_generation(self):
                    if self.process is None or self.process.poll() is not None:
                        return "transition"
                    return self.label
                def snapshot(self):
                    if not backup.exists():
                        with sqlite3.connect(data) as src, sqlite3.connect(backup) as dst:
                            src.backup(dst)
                        backup.chmod(0o600)
                    return hashlib.sha256(backup.read_bytes()).hexdigest()
                def verify_snapshot(self, digest):
                    if hashlib.sha256(backup.read_bytes()).hexdigest() != digest:
                        raise ValueError("snapshot digest mismatch")
                    with sqlite3.connect(backup) as db:
                        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            raise ValueError("snapshot invalid")
                def activate(self, label):
                    self.close()
                    self.process = subprocess.Popen([sys.executable, "-B", "-c", script, str(data), label],
                                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                    if not select.select([self.process.stdout], [], [], 5)[0]:
                        raise TimeoutError("fixture service did not start")
                    self.port = int(self.process.stdout.readline())
                    self.label = label
                def verify(self, label):
                    with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/ready", timeout=3) as response:
                        value = json.load(response)
                    if value != {"generation":label,"schema":"0046","payload":"preserve"}:
                        raise ValueError("fixture readiness failed")
            adapter = ProcessAdapter()
            self.addCleanup(adapter.close)
            adapter.activate("old")
            tx = m.Transaction(state, OLD, NEW, adapter)
            previous_pid = adapter.process.pid
            start = time.monotonic()
            self.assertEqual(tx.run("fresh"), "committed")
            upgraded = time.monotonic()-start
            self.assertNotEqual(previous_pid, adapter.process.pid)
            self.assertEqual(adapter.current_generation(), "new")
            start = time.monotonic()
            self.assertEqual(tx.run("rollback"), "rolled-back")
            rolled_back = time.monotonic()-start
            self.assertEqual(tx.run("verify"), "rolled-back")
            self.assertEqual(adapter.current_generation(), "old")
            with sqlite3.connect(data) as db:
                self.assertEqual(db.execute("select value from datum").fetchone()[0], "preserve")
            print(f"PRIVATE_PROCESS_FIXTURE upgrade_seconds={upgraded:.3f} rollback_seconds={rolled_back:.3f}")
            adapter.close()

if __name__ == "__main__":
    unittest.main()
