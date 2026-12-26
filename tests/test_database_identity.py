import hashlib
import json
import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest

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
        with sqlite3.connect(self.db) as c:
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
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE users SET role='admin'")
        self.check(False)

    def test_scope_mismatch(self):
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE control_api_keys SET scopes='[]'")
        self.check(False)

if __name__ == "__main__":
    unittest.main()
