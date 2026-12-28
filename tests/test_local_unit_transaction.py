"""Real filesystem recovery and failure-injection coverage, with systemd isolated."""
import importlib.util
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "local_units", Path(__file__).resolve().parents[1] / "oneclick/local-unit-transaction.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class UnitTransactionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / "state"
        self.config = self.root / "config"
        self.units = self.root / "units"
        self.bundle = self.root / "bundle"
        for path in (self.state, self.config, self.units, self.bundle / "units"):
            path.mkdir(parents=True)
        (self.bundle / "backend.env").write_text("CPTR_DATA_DIR=/var/lib/cptr/data\n")
        (self.bundle / "mcp.env").write_text("TOKEN=test-fixture\n")
        for unit in MODULE.UNITS:
            (self.bundle / "units" / unit).write_text("[Service]\nExecStart=/bin/true\n")
        self.calls = []
        self.tx = MODULE.Transaction(self.state, self.config, self.units, os.getgid(), self.run_command)
        # Group ownership requires privilege on the CI runner; test permissions on actual files.
        owner = patch.object(MODULE.os, "fchown")
        owner.start()
        self.addCleanup(owner.stop)

    def run_command(self, command):
        self.calls.append(command)
        return "not-found" if command[1] == "show" else ""

    def assert_clean(self):
        self.assertFalse(self.tx.journal.exists())
        for target in self.tx.targets:
            self.assertFalse(target.exists())
            self.assertEqual(list(target.parent.glob(".*.oneclick-*")), [])

    def test_commit_leaves_exact_files_and_permissions(self):
        self.tx.install(self.bundle)
        for index, target in enumerate(self.tx.targets):
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644 if index >= 2 else 0o640)
            self.assertEqual(list(target.parent.glob(".*.oneclick-*")), [])
        self.assertEqual(self.tx.targets[1].read_text(), "TOKEN=test-fixture\n")
        self.assertFalse(self.tx.journal.exists())
        self.assertEqual(self.calls[-1], ["systemctl", "daemon-reload"])

    def test_verify_missing_preserves_workspace(self):
        with self.assertRaises(OSError):
            self.tx.verify(self.bundle)
        self.assert_clean()
        self.assertEqual(self.calls, [])

    def test_verify_pending_preserves_journal(self):
        self.tx.record("a" * 32, "installing")
        before = self.tx.journal.read_bytes()
        with self.assertRaisesRegex(ValueError, "Pending"):
            self.tx.verify(self.bundle)
        self.assertEqual(self.tx.journal.read_bytes(), before)
        self.assertEqual(self.calls, [])

    def test_refuses_backend_environment_override(self):
        (self.bundle / "backend.env").write_text("CPTR_DATA_DIR=/tmp\n")
        with self.assertRaises(ValueError):
            self.tx.install(self.bundle)
        self.assert_clean()

    def test_existing_file_is_preserved(self):
        self.tx.targets[1].write_text("original")
        with self.assertRaises(ValueError):
            self.tx.install(self.bundle)
        self.assertEqual(self.tx.targets[1].read_text(), "original")
        self.assertFalse(self.tx.targets[0].exists())

    def test_broken_symlink_is_preserved(self):
        target = self.tx.targets[0]
        target.symlink_to(self.root / "missing")
        with self.assertRaises(ValueError):
            self.tx.install(self.bundle)
        self.assertTrue(target.is_symlink())

    def test_link_failure_recovers_every_file(self):
        real_link = os.link

        def fail_second(source, target):
            if target == self.tx.targets[1]:
                raise OSError("injected failure")
            return real_link(source, target)

        with patch.object(MODULE.os, "link", side_effect=fail_second):
            with self.assertRaises(OSError):
                self.tx.install(self.bundle)
        self.assert_clean()

    def test_reload_failure_rollback_then_retry(self):
        def fail_reload(command):
            if command == ["systemctl", "daemon-reload"]:
                raise subprocess.CalledProcessError(1, command)
            return self.run_command(command)

        self.tx.run = fail_reload
        with self.assertRaises(subprocess.CalledProcessError):
            self.tx.install(self.bundle)
        self.assertTrue(self.tx.journal.exists())
        self.tx.run = self.run_command
        self.tx.recover()
        self.assert_clean()

    def test_process_death_and_recovery(self):
        # A child exits immediately after publishing the first file, bypassing finally.
        pid = os.fork()
        if pid == 0:
            actual_link = os.link

            def terminate(source, target):
                actual_link(source, target)
                os._exit(91)

            with patch.object(MODULE.os, "link", side_effect=terminate):
                self.tx.install(self.bundle)
            os._exit(92)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 91)
        self.assertTrue(self.tx.journal.exists())
        self.assertTrue(self.tx.targets[0].exists())
        self.tx.recover()
        self.assert_clean()
        self.tx.recover()

    def test_committed_recovery_keeps_installed_files(self):
        transaction = "a" * 32
        target = self.tx.targets[0]
        scratch = self.tx.scratch(target, transaction)
        scratch.write_text("installed")
        os.link(scratch, target)
        self.tx.record(transaction, "committed")
        self.tx.recover()
        self.assertEqual(target.read_text(), "installed")
        self.assertFalse(scratch.exists())
        self.assertFalse(self.tx.journal.exists())

    def test_retry_sync_after_target_unlink(self):
        transaction = "c" * 32
        target = self.tx.targets[0]
        scratch = self.tx.scratch(target, transaction)
        scratch.write_text("ours")
        os.link(scratch, target)
        self.tx.record(transaction, "installing")
        with patch.object(MODULE, "sync_dir", side_effect=OSError("sync")):
            with self.assertRaisesRegex(OSError, "sync"):
                self.tx.recover()
        self.assertFalse(target.exists())
        self.assertTrue(self.tx.journal.exists())
        with patch.object(MODULE, "sync_dir", wraps=MODULE.sync_dir) as sync:
            self.tx.recover()
        self.assertIn(unittest.mock.call(self.config), sync.call_args_list)
        self.assertIn(unittest.mock.call(self.units), sync.call_args_list)
        self.assert_clean()

    def test_retry_sync_after_journal_unlink(self):
        self.tx.record("d" * 32, "committed")
        original = MODULE.sync_dir
        def fail(path):
            if path == self.state and not self.tx.journal.exists():
                raise OSError("journal sync")
            original(path)
        with patch.object(MODULE, "sync_dir", side_effect=fail):
            with self.assertRaisesRegex(OSError, "journal sync"):
                self.tx.recover()
        with patch.object(MODULE, "sync_dir", wraps=original) as sync:
            self.tx.recover()
        sync.assert_called_once_with(self.state)

    def test_recovery_preserves_replacement_file(self):
        transaction = "b" * 32
        target = self.tx.targets[0]
        scratch = self.tx.scratch(target, transaction)
        scratch.write_text("ours")
        target.write_text("external")
        self.tx.record(transaction, "installing")
        self.tx.recover()
        self.assertEqual(target.read_text(), "external")
        self.assertFalse(scratch.exists())


if __name__ == "__main__":
    unittest.main()
