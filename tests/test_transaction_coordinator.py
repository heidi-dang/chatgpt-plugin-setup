import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import json
import os

spec = importlib.util.spec_from_file_location("coordinator", Path(__file__).resolve().parents[1] / "oneclick/transaction-coordinator.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class Crash(BaseException):
    pass

class CoordinatorTests(unittest.TestCase):
    def scenario(self, point, expected):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for p in ("state", "destination", "state/child-0", "state/child-1"):
                (root / p).mkdir(mode=0o700)
            def fault(at):
                if at == point:
                    raise Crash(at)
            with self.assertRaises(Crash):
                mod.Coordinator(root, ("a", "b"), fault).begin({"a": b"A", "b": b"B"})
            tx = mod.Coordinator(root, ("a", "b"))
            self.assertEqual(tx.recover(), expected)
            self.assertEqual(tx.recover(), expected)
            for child in tx.children:
                self.assertEqual(list(child.state.glob("payload-*")), [])
                doc = child.read()
                if doc is not None:
                    self.assertEqual(doc["phase"], expected)
            for n, data in (("a", b"A"), ("b", b"B")):
                target = root / "destination" / n
                if expected == "committed":
                    self.assertEqual(target.read_bytes(), data)
                else:
                    self.assertFalse(target.exists())

def add(point, expected):
    def test(self):
        self.scenario(point, expected)
    setattr(CoordinatorTests, "test_" + point.replace(":", "_").replace("-", "_"), test)

for i in range(2):
    for p in ("after_journal:planned", "after_journal:publishing", "after_stage", "after_journal:published", "after_publish"):
        add(str(i) + ":" + p, "rolled-back")
    for p in ("after_journal:committing", "after_journal:committed"):
        add(str(i) + ":" + p, "committed")
add("global:applying", "rolled-back")
add("global:commit", "committed")
add("global:committed", "committed")

class BoundaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for p in ("state", "destination", "state/child-0", "state/child-1"):
            (self.root / p).mkdir(mode=0o700)

    def tx(self, fault=None):
        return mod.Coordinator(self.root, ("a", "b"), fault)

    def interrupt(self):
        def fault(point):
            if point == "1:after_publish":
                raise Crash(point)
        with self.assertRaises(Crash):
            self.tx(fault).begin({"a": b"A", "b": b"B"})

    def test_independent_child_commit_blocked(self):
        self.interrupt()
        with self.assertRaisesRegex(mod.rb.RollbackError, "Parent"):
            mod.rb.Transaction(self.root / "state/child-0", self.root / "destination", "a").commit()
        self.assertEqual(self.tx().recover(), "rolled-back")

    def test_independent_child_rollback_blocked(self):
        self.interrupt()
        with self.assertRaisesRegex(mod.rb.RollbackError, "Parent"):
            self.tx().children[0].rollback()
        self.assertEqual((self.root / "destination/a").read_bytes(), b"A")
        self.assertEqual((self.root / "destination/b").read_bytes(), b"B")

    def test_concurrent_recovery_blocked(self):
        with self.tx().locked():
            with self.assertRaises(BlockingIOError):
                self.tx().recover()

    def test_foreign_target_preserved(self):
        self.interrupt()
        target = self.root / "destination/b"
        target.write_bytes(b"foreign")
        with self.assertRaises(mod.rb.RollbackError):
            self.tx().recover()
        self.assertEqual(target.read_bytes(), b"foreign")

    def test_preexisting_target_preserved(self):
        target = self.root / "destination/a"
        target.write_bytes(b"foreign")
        with self.assertRaises(mod.rb.RollbackError):
            self.tx().begin({"a": b"A", "b": b"B"})
        self.assertEqual(target.read_bytes(), b"foreign")

    def test_rollback_interruption(self):
        self.interrupt()
        def fault(point):
            if point == "1:after_target_removal":
                raise Crash(point)
        with self.assertRaises(Crash):
            self.tx(fault).recover()
        self.assertEqual(self.tx().recover(), "rolled-back")

    def test_rollback_intent_interruption(self):
        self.interrupt()
        def fault(point):
            if point == "global:rollback":
                raise Crash(point)
        with self.assertRaises(Crash):
            self.tx(fault).recover()
        self.assertEqual(self.tx().recover(), "rolled-back")

    def test_wrong_manifest_rejected(self):
        self.interrupt()
        with self.assertRaises(mod.rb.RollbackError):
            mod.Coordinator(self.root, ("b", "a")).recover()
        self.assertEqual((self.root / "destination/a").read_bytes(), b"A")
        self.assertEqual((self.root / "destination/b").read_bytes(), b"B")

    def test_empty_recovery(self):
        self.assertEqual(self.tx().recover(), "none")

    def test_duplicate_names_rejected(self):
        with self.assertRaises(mod.rb.RollbackError):
            mod.Coordinator(self.root, ("a", "a"))

    def test_invalid_payload_rejected(self):
        with self.assertRaises(mod.rb.RollbackError):
            self.tx().begin({"a": b"A", "b": "B"})
        self.assertEqual(list((self.root / "destination").iterdir()), [])
        self.assertFalse((self.root / "state/coordinator.json").exists())

class AdditionalTests(unittest.TestCase):
    setUp = BoundaryTests.setUp
    tx = BoundaryTests.tx
    interrupt = BoundaryTests.interrupt
    def test_parent_temp_sync_failure_preserves_foreign(self):
        state = self.root / "state"
        foreign = state / ".coordinator-foreign"
        foreign.write_bytes(b"keep")
        original = os.fsync
        def fail(fd):
            import stat
            if stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("parent journal sync")
            original(fd)
        with patch.object(mod.rb.os, "fsync", side_effect=fail):
            with self.assertRaisesRegex(OSError, "parent journal sync"):
                self.tx().begin({"a": b"A", "b": b"B"})
        self.assertEqual(list(state.glob(".coordinator-*")), [foreign])
        self.assertEqual(foreign.read_bytes(), b"keep")
        self.assertIsNone(self.tx().read())
        self.assertEqual(list((self.root / "destination").iterdir()), [])
        self.assertEqual(self.tx().begin({"a": b"A", "b": b"B"}), "committed")

    def test_parent_replace_failure_preserves_decision(self):
        self.interrupt()
        tx = self.tx()
        before = tx.path.read_bytes()
        with patch.object(mod.os, "replace", side_effect=OSError("replace")):
            with self.assertRaisesRegex(OSError, "replace"):
                tx.recover()
        self.assertEqual(tx.path.read_bytes(), before)
        self.assertEqual(list(tx.state.glob(".coordinator-*")), [])
        self.assertEqual((tx.dest / "a").read_bytes(), b"A")
        self.assertEqual((tx.dest / "b").read_bytes(), b"B")
        self.assertEqual(self.tx().recover(), "rolled-back")

    def test_fsync_failure_before_commit(self):
        original = mod.rb.sync_directory
        def fail_after_intent(path):
            if (self.root / "state/coordinator.json").exists():
                raise OSError("injected fsync")
            original(path)
        with patch.object(mod.rb, "sync_directory", side_effect=fail_after_intent):
            with self.assertRaises(OSError):
                self.tx().begin({"a": b"A", "b": b"B"})
        self.assertEqual(self.tx().recover(), "rolled-back")

    def test_commit_recovery_fsync_failure(self):
        def fault(point):
            if point == "global:commit":
                raise Crash(point)
        with self.assertRaises(Crash):
            self.tx(fault).begin({"a": b"A", "b": b"B"})
        with patch.object(mod.rb, "sync_directory", side_effect=OSError("injected fsync")):
            with self.assertRaises(OSError):
                self.tx().recover()
        self.assertEqual(self.tx().recover(), "committed")

    def test_legacy_journal_refused(self):
        self.interrupt()
        p = self.root / "state/child-0/rollback.json"
        doc = json.loads(p.read_text())
        doc["version"] = 1
        del doc["binding"]
        p.write_text(json.dumps(doc))
        with self.assertRaisesRegex(mod.rb.RollbackError, "Legacy journal"):
            self.tx().recover()
        self.assertEqual((self.root / "destination/a").read_bytes(), b"A")

    def test_child_guard_before_parent_journal(self):
        with self.assertRaisesRegex(mod.rb.RollbackError, "Parent"):
            self.tx().children[0].begin(b"A")
        self.assertEqual(list((self.root / "destination").iterdir()), [])
        self.assertFalse((self.root / "state/child-0/rollback.json").exists())

    def test_corrupt_parent_journal(self):
        self.interrupt()
        (self.root / "state/coordinator.json").write_text("invalid")
        with self.assertRaises(ValueError):
            self.tx().recover()

    def test_symlink_parent_journal(self):
        outside = self.root / "outside"
        outside.write_text("keep")
        (self.root / "state/coordinator.json").symlink_to(outside)
        with self.assertRaises(OSError):
            self.tx().recover()
        self.assertEqual(outside.read_text(), "keep")

    def test_successful_multi_file_commit(self):
        self.assertEqual(self.tx().begin({"a": b"A", "b": b"B"}), "committed")
        self.assertEqual(self.tx().recover(), "committed")

    def test_reuse_rejected(self):
        self.tx().begin({"a": b"A", "b": b"B"})
        with self.assertRaises(mod.rb.RollbackError):
            self.tx().begin({"a": b"X", "b": b"Y"})
        self.assertEqual((self.root / "destination/a").read_bytes(), b"A")
        self.assertEqual((self.root / "destination/b").read_bytes(), b"B")

class OwnershipTests(unittest.TestCase):
    setUp = BoundaryTests.setUp
    tx = BoundaryTests.tx
    interrupt = BoundaryTests.interrupt

    def test_foreign_child_id_preserved(self):
        self.interrupt()
        p = self.root / "state/child-0/rollback.json"
        doc = json.loads(p.read_text())
        doc["transaction"] = "f" * 32
        p.write_text(json.dumps(doc))
        with self.assertRaisesRegex(mod.rb.RollbackError, "Foreign child"):
            self.tx().recover()
        self.assertEqual((self.root / "destination/a").read_bytes(), b"A")
        self.assertEqual((self.root / "destination/b").read_bytes(), b"B")

    def test_other_thread_cannot_operate_child(self):
        from concurrent.futures import ThreadPoolExecutor
        tx = self.tx()
        with tx.locked(), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(tx.children[0].begin, b"A")
            with self.assertRaisesRegex(mod.rb.RollbackError, "Parent"):
                future.result(timeout=5)
        self.assertFalse((self.root / "destination/a").exists())

class FinalBoundaryTests(unittest.TestCase):
    setUp = BoundaryTests.setUp
    tx = BoundaryTests.tx
    interrupt = BoundaryTests.interrupt

    def test_legacy_parent_preserved(self):
        self.interrupt()
        p = self.root / "state/coordinator.json"
        doc = json.loads(p.read_text())
        doc["version"] = 1
        del doc["ids"]
        p.write_text(json.dumps(doc))
        before = p.read_bytes()
        for action in (self.tx().recover, lambda: self.tx().begin({"a": b"X", "b": b"Y"})):
            with self.assertRaisesRegex(mod.rb.RollbackError, "Legacy coordinator"):
                action()
            self.assertEqual(p.read_bytes(), before)
            self.assertEqual((self.root / "destination/a").read_bytes(), b"A")
            self.assertEqual((self.root / "destination/b").read_bytes(), b"B")

    def test_terminal_rollback_sync_failure(self):
        self.interrupt()
        self.assertEqual(self.tx().recover(), "rolled-back")
        with patch.object(mod.rb, "sync_directory", side_effect=OSError("fixture")):
            with self.assertRaises(OSError):
                self.tx().recover()
        self.assertEqual(self.tx().recover(), "rolled-back")
        self.assertEqual(list((self.root / "destination").iterdir()), [])

    def test_terminal_rollback_foreign_target_preserved(self):
        self.interrupt()
        self.assertEqual(self.tx().recover(), "rolled-back")
        p = self.root / "destination/a"
        p.write_bytes(b"foreign")
        with self.assertRaisesRegex(mod.rb.RollbackError, "Unexpected target"):
            self.tx().recover()
        self.assertEqual(p.read_bytes(), b"foreign")

if __name__ == "__main__":
    unittest.main()
