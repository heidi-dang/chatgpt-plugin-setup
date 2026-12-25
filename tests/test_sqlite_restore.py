import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

restore = runpy.run_path(str(Path(__file__).resolve().parents[1] / "oneclick/sqlite-restore.py"))["restore"]


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = Path(self.tmp.name) / "snapshot.db"
        self.dest = Path(self.tmp.name) / "isolated" / "app.db"
        self.dest.parent.mkdir(mode=0o700)
        self.db = sqlite3.connect(self.source)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE alembic_version(version_num TEXT);
            INSERT INTO alembic_version VALUES ('0046');
            CREATE TABLE config(key TEXT PRIMARY KEY, value TEXT, updated_at INTEGER);
            INSERT INTO config VALUES ('fixture', '42', NULL);
            CREATE TABLE users(id TEXT PRIMARY KEY);
            CREATE TABLE workbench_sessions(id TEXT PRIMARY KEY);
            CREATE TABLE admin_session_grants(id TEXT, workbench_session_id TEXT, user_id TEXT REFERENCES users(id), granted_at INTEGER, expires_at INTEGER, revoked_at INTEGER);
            CREATE TABLE admin_session_grant_events(id TEXT, workbench_session_id TEXT, user_id TEXT, action TEXT, details TEXT, created_at INTEGER);
        """)

    def test_restore_wal(self):
        self.db.execute("INSERT INTO config VALUES ('uncommitted', '99', NULL)")
        restore(self.source, self.dest)
        with sqlite3.connect(self.dest) as db:
            self.assertEqual(db.execute("SELECT key,value FROM config").fetchall(), [("fixture","42")])
        self.assertEqual(self.dest.stat().st_mode & 0o777, 0o600)

    def test_wrong_revision(self):
        self.db.execute("UPDATE alembic_version SET version_num='0045'")
        self.db.commit()
        with self.assertRaises(ValueError):
            restore(self.source, self.dest)
        self.assertFalse(self.dest.exists())

    def test_missing_table(self):
        self.db.execute("DROP TABLE admin_session_grants")
        with self.assertRaises(ValueError):
            restore(self.source, self.dest)
        self.assertFalse(self.dest.exists())

    def test_foreign_key_violation(self):
        self.db.execute("INSERT INTO admin_session_grants(id,user_id) VALUES ('a','missing')")
        self.db.commit()
        with self.assertRaises(ValueError):
            restore(self.source, self.dest)
        self.assertFalse(self.dest.exists())

    def test_corruption(self):
        bad = self.source.with_name("bad.db")
        bad.write_bytes(b"invalid database")
        with self.assertRaises(sqlite3.DatabaseError):
            restore(bad, self.dest)
        self.assertFalse(self.dest.exists())

    def test_existing_destination(self):
        self.dest.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            restore(self.source, self.dest)
        self.assertEqual(self.dest.read_bytes(), b"keep")

    def test_public_directory(self):
        self.dest.parent.chmod(0o755)
        with self.assertRaises(ValueError):
            restore(self.source, self.dest)
        self.assertFalse(self.dest.exists())

    def test_interrupted_before_publication(self):
        with patch.object(os, "fsync", side_effect=OSError("injected")):
            with self.assertRaises(OSError):
                restore(self.source, self.dest)
        self.assertFalse(self.dest.exists())

    def test_interrupted_after_publication(self):
        sync = os.fsync
        calls = []
        def fail_second(fd):
            calls.append(fd)
            if len(calls) == 2:
                raise OSError("injected")
            sync(fd)
        with patch.object(os, "fsync", side_effect=fail_second):
            with self.assertRaises(OSError):
                restore(self.source, self.dest)
        with sqlite3.connect(self.dest) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        with self.assertRaises(ValueError):
            restore(self.source, self.dest)


if __name__ == "__main__":
    unittest.main()
