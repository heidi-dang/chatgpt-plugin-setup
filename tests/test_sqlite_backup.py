import importlib.util
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("snapshot", Path(__file__).resolve().parents[1] / "oneclick/sqlite-backup.py")
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = Path(self.tmp.name) / "source.db"
        self.dest = Path(self.tmp.name) / "backup.db"
        self.db = sqlite3.connect(self.source)
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE data (value INTEGER)")
        self.db.execute("INSERT INTO data VALUES (42)")
        self.db.commit()

    def test_wal_snapshot_excludes_uncommitted(self):
        self.db.execute("INSERT INTO data VALUES (99)")
        snapshot.backup(self.source, self.dest)
        with sqlite3.connect(self.dest) as db:
            self.assertEqual(db.execute("SELECT value FROM data").fetchall(), [(42,)])
        self.assertEqual(self.dest.stat().st_mode & 0o777, 0o600)

    def test_no_overwrite(self):
        self.dest.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            snapshot.backup(self.source, self.dest)
        self.assertEqual(self.dest.read_bytes(), b"existing")

    def test_corruption(self):
        bad = self.source.with_name("bad.db")
        bad.write_bytes(b"not sqlite")
        with self.assertRaises(sqlite3.DatabaseError):
            snapshot.backup(bad, self.dest)
        self.assertFalse(self.dest.exists())

    def test_prepublication_sync_failure(self):
        with patch.object(snapshot.os, "fsync", side_effect=OSError("injected")):
            with self.assertRaises(OSError):
                snapshot.backup(self.source, self.dest)
        self.assertFalse(self.dest.exists())

    def test_publication_failure(self):
        with patch.object(snapshot.os, "link", side_effect=OSError("injected")):
            with self.assertRaises(OSError):
                snapshot.backup(self.source, self.dest)
        self.assertFalse(self.dest.exists())

    def test_sidecar_destination(self):
        for suffix in ("-wal", "-shm", "-journal"):
            with self.assertRaises(ValueError):
                snapshot.backup(self.source, Path(str(self.source) + suffix))

    def test_postpublication_sync_failure(self):
        real_sync = os.fsync
        calls = []
        def sync(fd):
            calls.append(fd)
            if len(calls) == 2:
                raise OSError("injected directory sync failure")
            return real_sync(fd)
        with patch.object(snapshot.os, "fsync", side_effect=sync):
            with self.assertRaises(OSError):
                snapshot.backup(self.source, self.dest)
        with sqlite3.connect(self.dest) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(db.execute("SELECT value FROM data").fetchall(), [(42,)])
        with self.assertRaises(FileExistsError):
            snapshot.backup(self.source, self.dest)

    def test_symlink_source(self):
        link = self.source.with_name("link.db")
        link.symlink_to(self.source)
        with self.assertRaises(ValueError):
            snapshot.backup(link, self.dest)


if __name__ == "__main__":
    unittest.main()
