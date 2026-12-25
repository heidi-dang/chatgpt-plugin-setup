"""Historical C1 v1 journal shapes from fe67dc641109ba00b5bf7af941769bc69823193c.
Synthetic identities; no legacy executable is invoked.
"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import importlib.util

spec = importlib.util.spec_from_file_location("rollback", Path(__file__).resolve().parents[1] / "oneclick/rollback-journal.py")
rb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rb)

class LegacyTests(unittest.TestCase):
    def check_phase(self, phase):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state, dest = root / "state", root / "dest"
            state.mkdir(mode=0o700)
            dest.mkdir(mode=0o700)
            target = dest / "file"
            target.write_bytes(b"fixture")
            target.chmod(0o600)
            known = phase in ("published", "committing", "committed", "rolling-back", "rolled-back")
            doc = {"version": 1, "transaction": "a"*32, "phase": phase,
                   "target": "file", "identity": rb.identity(target.stat()) if known else None,
                   "digest": hashlib.sha256(b"fixture").hexdigest() if known else None}
            journal = state / "rollback.json"
            journal.write_text(json.dumps(doc))
            journal.chmod(0o600)
            before = journal.read_bytes()
            tx = rb.Transaction(state, dest, "file")
            for action in (tx.recover, tx.rollback, tx.commit):
                with self.assertRaisesRegex(rb.RollbackError, "Legacy journal"):
                    action()
                self.assertEqual(journal.read_bytes(), before)
                self.assertEqual(target.read_bytes(), b"fixture")

    def test_planned(self):
        self.check_phase("planned")

    def test_publishing(self):
        self.check_phase("publishing")

    def test_published(self):
        self.check_phase("published")

    def test_committing(self):
        self.check_phase("committing")

    def test_committed(self):
        self.check_phase("committed")

    def test_rolling_back(self):
        self.check_phase("rolling-back")

    def test_rolled_back(self):
        self.check_phase("rolled-back")

if __name__ == "__main__":
    unittest.main()
