"""C1 isolated durable publication/rollback interruption regressions."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("rollback", Path(__file__).resolve().parents[1] / "oneclick/rollback-journal.py")
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class Crash(BaseException):
    pass


class RollbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "journal"
        self.dest = self.root / "destination"
        self.state.mkdir(mode=0o700)
        self.dest.mkdir(mode=0o700)

    def make(self, fault=None):
        return MOD.Transaction(self.state, self.dest, "artifact.txt", fault=fault)

    def crash_on(self, point):
        def fault(at):
            if at == point:
                raise Crash(at)
        return fault

    def test_deferred_commit(self):
        tx = self.make()
        tx.begin(b"payload", defer_commit=True)
        self.assertEqual(tx.read()["phase"], "published")
        self.assertEqual(self.make().commit(), "committed")
        self.assertEqual(self.make().commit(), "committed")

    def test_deferred_rollback(self):
        self.make().begin(b"payload", defer_commit=True)
        self.assertTrue(self.make().rollback())
        self.assertFalse((self.dest / "artifact.txt").exists())

    def test_destination_replacement_rejected(self):
        self.make().begin(b"payload", defer_commit=True)
        old = self.root / "old"
        self.dest.rename(old)
        self.dest.mkdir(mode=0o700)
        with self.assertRaises(MOD.RollbackError):
            self.make().rollback()
        self.assertEqual((old / "artifact.txt").read_bytes(), b"payload")

    def test_commit_before_publication_rejected(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_journal:published")).begin(b"payload")
        with self.assertRaises(MOD.RollbackError):
            self.make().commit()
        self.assertFalse((self.dest / "artifact.txt").exists())

    def test_committed_publication_is_preserved(self):
        tx = self.make()
        tx.begin(b"committed")
        self.assertEqual((self.dest / "artifact.txt").read_bytes(), b"committed")
        with self.assertRaisesRegex(MOD.RollbackError, "Committed publication"):
            tx.rollback()

    def test_planned_crash_is_rolled_back(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_journal:planned")).begin(b"payload")
        self.assertTrue(self.make().rollback())
        self.assertFalse((self.dest / "artifact.txt").exists())
        self.assertFalse(self.make().rollback())

    def test_after_stage_crash_discards_private_stage(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_stage")).begin(b"payload")
        self.make().rollback()
        self.assertEqual(list(self.state.glob("payload-*")), [])

    def test_after_publish_crash_removes_only_owned_file(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_publish")).begin(b"payload")
        self.assertTrue((self.dest / "artifact.txt").exists())
        self.make().rollback()
        self.assertFalse((self.dest / "artifact.txt").exists())

    def test_crash_during_rollback_is_resumable(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_publish")).begin(b"payload")
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_target_removal")).rollback()
        self.assertTrue(self.make().rollback())
        self.assertEqual(self.make().read()["phase"], "rolled-back")

    def test_foreign_replacement_is_preserved(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_publish")).begin(b"payload")
        target = self.dest / "artifact.txt"
        target.unlink()
        target.write_bytes(b"foreign")
        with self.assertRaisesRegex(MOD.RollbackError, "Foreign or modified"):
            self.make().rollback()
        self.assertEqual(target.read_bytes(), b"foreign")

    def test_commit_intent_crash_rolls_forward(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_journal:committing")).begin(b"payload")
        self.assertEqual(self.make().recover(), "committed")
        self.assertEqual((self.dest / "artifact.txt").read_bytes(), b"payload")
        self.assertEqual(list(self.state.glob("payload-*")), [])
        self.assertEqual(self.make().recover(), "committed")

    def test_committed_cleanup_crash_recovers(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_journal:committed")).begin(b"payload")
        self.assertEqual(self.make().recover(), "committed")
        self.assertEqual(list(self.state.glob("payload-*")), [])

    def test_missing_committed_target_fails_closed(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_journal:committing")).begin(b"payload")
        (self.dest / "artifact.txt").unlink()
        with self.assertRaisesRegex(MOD.RollbackError, "Committed target"):
            self.make().recover()
        self.assertEqual(self.make().read()["phase"], "committing")

    def test_recover_interrupted_publish_rolls_back(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_publish")).begin(b"payload")
        self.assertEqual(self.make().recover(), "rolled-back")
        self.assertFalse((self.dest / "artifact.txt").exists())

    def test_in_place_modification_is_preserved(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_publish")).begin(b"payload")
        target = self.dest / "artifact.txt"
        target.write_bytes(b"changed")
        with self.assertRaisesRegex(MOD.RollbackError, "Foreign or modified"):
            self.make().rollback()
        self.assertEqual(target.read_bytes(), b"changed")

    def test_journal_symlink_is_refused(self):
        outside = self.root / "outside"
        outside.write_text("keep")
        (self.state / MOD.JOURNAL).symlink_to(outside)
        with self.assertRaises(OSError):
            self.make().rollback()
        self.assertEqual(outside.read_text(), "keep")

    def test_after_published_intent_recovers_before_publication(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_journal:published")).begin(b"payload")
        self.assertFalse((self.dest / "artifact.txt").exists())
        self.make().rollback()
        self.assertEqual(list(self.state.glob("payload-*")), [])

    def test_invalid_transition_is_rejected(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_journal:planned")).begin(b"payload")
        tx = self.make()
        tx.doc = tx.read()
        with self.assertRaisesRegex(MOD.RollbackError, "Invalid rollback transition"):
            tx.transition("committed")

    def test_corrupt_journal_fails_closed(self):
        (self.state / MOD.JOURNAL).write_text("not json")
        (self.state / MOD.JOURNAL).chmod(0o600)
        with self.assertRaisesRegex(MOD.RollbackError, "Malformed"):
            self.make().rollback()

    def test_symlink_target_is_preserved(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_publish")).begin(b"payload")
        target = self.dest / "artifact.txt"
        target.unlink()
        outside = self.root / "outside"
        outside.write_text("keep")
        target.symlink_to(outside)
        with self.assertRaisesRegex(MOD.RollbackError, "Foreign or modified"):
            self.make().rollback()
        self.assertEqual(outside.read_text(), "keep")

    def test_untrusted_state_directory_fails_closed(self):
        self.state.chmod(0o777)
        with self.assertRaisesRegex(MOD.RollbackError, "Untrusted private directory"):
            self.make()

    def test_invalid_phase_and_identity_fail_closed(self):
        with self.assertRaises(Crash):
            self.make(self.crash_on("after_publish")).begin(b"payload")
        journal = self.state / MOD.JOURNAL
        document = json.loads(journal.read_text())
        document["phase"] = "committed"
        document["identity"] = None
        journal.write_text(json.dumps(document))
        journal.chmod(0o600)
        with self.assertRaisesRegex(MOD.RollbackError, "Inconsistent"):
            self.make().rollback()


class CleanupSyncTests(unittest.TestCase):
    setUp = RollbackTests.setUp
    make = RollbackTests.make
    def test_zero_payload_write(self):
        from unittest.mock import patch
        original = os.write
        def write(fd, data):
            if bytes(data) == b"payload":
                # Raise on a second attempt so the old implementation cannot hang CI.
                if write.seen:
                    raise AssertionError("zero write retried")
                write.seen = True
                return 0
            return original(fd, data)
        write.seen = False
        with patch.object(MOD.os, "write", side_effect=write):
            with self.assertRaisesRegex(OSError, "Short payload"):
                self.make().begin(b"payload")
        self.assertEqual(self.make().recover(), "rolled-back")
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(list(self.state.glob("payload-*")), [])

    def test_failed_journal_sync_cleans_own_temp(self):
        from unittest.mock import patch
        foreign = self.state / ".rollback-foreign"
        foreign.write_bytes(b"keep")
        with patch.object(MOD.os, "fsync", side_effect=[OSError("file sync"), None]):
            with self.assertRaisesRegex(OSError, "file sync"):
                self.make().begin(b"payload")
        self.assertEqual(list(self.state.glob(".rollback-*")), [foreign])
        self.assertEqual(foreign.read_bytes(), b"keep")
        self.assertIsNone(self.make().read())

    def test_terminal_foreign_target_and_stage_preserved(self):
        tx = self.make()
        tx.begin(b"payload", defer_commit=True)
        tx.rollback()
        for path in (tx.target, tx._staged()):
            path.write_bytes(b"foreign")
            with self.assertRaisesRegex(MOD.RollbackError, "Unexpected file"):
                self.make().recover()
            self.assertEqual(path.read_bytes(), b"foreign")
            path.unlink()
        self.assertEqual(self.make().recover(), "rolled-back")

    def test_commit_unlink_sync_retry(self):
        from unittest.mock import patch
        tx = self.make()
        tx.begin(b"payload", defer_commit=True)
        original = MOD.sync_directory
        def fail(path):
            if path == self.state and not list(self.state.glob("payload-*")):
                raise OSError("post-unlink sync")
            original(path)
        with patch.object(MOD, "sync_directory", side_effect=fail):
            with self.assertRaisesRegex(OSError, "post-unlink"):
                self.make().commit()
        self.assertEqual(self.make().read()["phase"], "committed")
        self.assertEqual(self.make().recover(), "committed")
        self.assertEqual((self.dest / "artifact.txt").read_bytes(), b"payload")
        self.assertEqual(list(self.state.glob("payload-*")), [])

if __name__ == "__main__":
    unittest.main()
