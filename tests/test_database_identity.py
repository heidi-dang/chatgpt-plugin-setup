import contextlib
import hashlib
import select
import subprocess
import sys
import json
import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

verify = runpy.run_path(str(Path(__file__).resolve().parents[1] / "oneclick/verify-database-identity.py"))["verify"]

class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.token = self.root / "oneclick-bootstrap.env"
        self.token.write_text("CPTR_API_TOKEN=" + "A"*64 + "\n")
        self.token.chmod(0o600)
        self.db = self.root / "app.db"
        with contextlib.closing(sqlite3.connect(self.db)) as c, c:
            c.executescript("CREATE TABLE alembic_version(version_num); INSERT INTO alembic_version VALUES ('0046'); CREATE TABLE users(id,role); INSERT INTO users VALUES ('u','user'); CREATE TABLE auths(user_id,username); INSERT INTO auths VALUES ('u','cptr-oneclick'); CREATE TABLE control_api_keys(user_id,name,key_hash,scopes);")
            c.execute("INSERT INTO control_api_keys VALUES (?,?,?,?)", ("u","oneclick-readonly",hashlib.sha256(b"A"*64).hexdigest(),json.dumps(["workspace:read","task:read","coding:read","git:read"])))

    def check(self, success):
        before = {p.name:p.read_bytes() for p in self.root.iterdir()}
        if success:
            verify(self.root)
        else:
            with self.assertRaises((ValueError, OSError, sqlite3.Error)):
                verify(self.root)
        self.assertEqual(before, {p.name:p.read_bytes() for p in self.root.iterdir()})

    def test_valid(self):
        self.check(True)

    def test_mismatch(self):
        self.token.write_text("CPTR_API_TOKEN="+"B"*64+"\n")
        self.check(False)

    def test_missing_db(self):
        self.db.unlink()
        self.check(False)

    def test_rollback_journal_refused(self):
        (self.root / "app.db-journal").write_bytes(b"pending")
        self.check(False)

    def test_invalid_wal_refused(self):
        (self.root / "app.db-wal").write_bytes(b"pending")
        self.check(False)

    def test_admin_refused(self):
        with contextlib.closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE users SET role='admin'")
        self.check(False)

    def test_scope_mismatch(self):
        with contextlib.closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE control_api_keys SET scopes='[]'")
        self.check(False)

    def test_scope_mapping_refused(self):
        with contextlib.closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE control_api_keys SET scopes=?", (json.dumps(dict.fromkeys(["workspace:read", "task:read", "coding:read", "git:read"])),))
        self.check(False)

    def crashed_writer_wal(self):
        code = """import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1])
c.execute("PRAGMA journal_mode=WAL")
c.execute("PRAGMA wal_autocheckpoint=0")
c.execute("UPDATE users SET role='admin'")
c.commit()
os._exit(19)
"""
        result = subprocess.run([sys.executable, "-c", code, str(self.db)], timeout=10)
        self.assertEqual(result.returncode, 19)
        wal = self.root / "app.db-wal"
        self.assertGreater(wal.stat().st_size, 32)
        return wal

    def test_crashed_writer_committed_wal_is_authoritative(self):
        self.crashed_writer_wal()
        # Main-file identity alone would pass. The committed WAL must cause
        # rejection without checkpointing, deleting or modifying source files.
        before = {p.name:p.read_bytes() for p in self.root.iterdir()}
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            verify(self.root)
        self.assertEqual(before, {p.name:p.read_bytes() for p in self.root.iterdir()})

    def test_corrupt_wal_header_cannot_fall_back_to_main_file(self):
        wal = self.crashed_writer_wal()
        raw = bytearray(wal.read_bytes())
        raw[24] ^= 1
        wal.write_bytes(raw)
        before = {p.name:p.read_bytes() for p in self.root.iterdir()}
        with self.assertRaisesRegex(ValueError, "header checksum"):
            verify(self.root)
        self.assertEqual(before, {p.name:p.read_bytes() for p in self.root.iterdir()})

    def test_corrupt_wal_frame_cannot_fall_back_to_main_file(self):
        wal = self.crashed_writer_wal()
        raw = bytearray(wal.read_bytes())
        raw[32 + 24] ^= 1
        wal.write_bytes(raw)
        before = {p.name:p.read_bytes() for p in self.root.iterdir()}
        with self.assertRaisesRegex(ValueError, "frame checksum"):
            verify(self.root)
        self.assertEqual(before, {p.name:p.read_bytes() for p in self.root.iterdir()})

    def test_corrupt_first_wal_frame_salt_refused(self):
        wal = self.crashed_writer_wal()
        raw = bytearray(wal.read_bytes())
        raw[32 + 12] ^= 1
        wal.write_bytes(raw)
        before = {p.name:p.read_bytes() for p in self.root.iterdir()}
        with self.assertRaisesRegex(ValueError, "frame salt"):
            verify(self.root)
        self.assertEqual(before, {p.name:p.read_bytes() for p in self.root.iterdir()})

    def test_valid_wal_reset_with_stale_generation_tail(self):
        code = """import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1])
c.execute("PRAGMA journal_mode=WAL")
c.execute("PRAGMA wal_autocheckpoint=0")
c.execute("CREATE TABLE filler(data)")
c.executemany("INSERT INTO filler VALUES (?)", [(b'x'*4096,)]*32)
c.commit()
assert c.execute("PRAGMA wal_checkpoint(RESTART)").fetchone()[0] == 0
c.execute("UPDATE filler SET data=? WHERE rowid=1", (b'y'*4096,))
c.commit()
os._exit(19)
"""
        result = subprocess.run([sys.executable, "-c", code, str(self.db)], timeout=10)
        self.assertEqual(result.returncode, 19)
        raw = (self.root / "app.db-wal").read_bytes()
        page_size = int.from_bytes(raw[8:12], "big")
        salts = [raw[i+8:i+16] for i in range(32, len(raw), 24+page_size)]
        self.assertIn(raw[16:24], salts)
        self.assertTrue(any(salt != raw[16:24] for salt in salts))
        self.check(True)

    def test_verifier_holds_lock_while_copying(self):
        import shutil
        original = shutil.copyfileobj
        attempted = []
        def try_writer(source, dest, *args, **kwargs):
            code = "import sqlite3,sys; c=sqlite3.connect(sys.argv[1],timeout=0); c.execute('BEGIN IMMEDIATE'); c.execute('UPDATE users SET role=\"admin\"'); c.commit()"
            result = subprocess.run([sys.executable, "-c", code, str(self.db)], capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("database is locked", result.stderr)
            attempted.append(True)
            return original(source, dest, *args, **kwargs)
        with patch.object(shutil, "copyfileobj", side_effect=try_writer):
            self.check(True)
        self.assertEqual(attempted, [True])

    def test_active_sqlite_transaction_refused(self):
        for mode in ("delete", "wal"):
            with self.subTest(mode=mode):
                code = "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute('PRAGMA journal_mode='+sys.argv[2]); c.execute('BEGIN'); c.execute('SELECT * FROM users').fetchall(); print('ready',flush=True); sys.stdin.read()"
                with subprocess.Popen([sys.executable, "-c", code, str(self.db), mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
                    try:
                        self.assertTrue(select.select([child.stdout], [], [], 10)[0])
                        self.assertEqual(child.stdout.readline().strip(), "ready")
                        before = {p.name:p.read_bytes() for p in self.root.iterdir()}
                        with self.assertRaisesRegex(ValueError, "not quiescent"):
                            verify(self.root)
                        self.assertEqual(before, {p.name:p.read_bytes() for p in self.root.iterdir()})
                    finally:
                        child.stdin.close()
                        child.wait(timeout=10)
                self.check(True)

if __name__ == "__main__":
    unittest.main()

