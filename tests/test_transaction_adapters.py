"""Exercise the actual isolated installer CLI with private synthetic fixtures."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "oneclick/transaction-adapters.py"
spec = importlib.util.spec_from_file_location("adapter", SCRIPT)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)

class AdapterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "workspace"
        self.bundle = Path(tmp.name) / "bundle"
        for p in (self.root, self.bundle, self.root / "state", self.root / "destination"):
            p.mkdir(mode=0o700)
        for i, name in enumerate(adapter.NAMES):
            (self.root / "state" / ("child-" + str(i))).mkdir(mode=0o700)
            p = self.bundle / name
            p.write_bytes(("fixture:" + name).encode())
            p.chmod(0o600)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), str(self.root), *args],
                              capture_output=True, text=True, check=True)

    def test_cli_install_and_recover(self):
        self.assertEqual(self.cli("--bundle", str(self.bundle)).stdout.strip(), "committed")
        self.assertEqual(self.cli("--recover").stdout.strip(), "committed")
        for name in adapter.NAMES:
            self.assertEqual((self.root / "destination" / name).read_bytes(),
                             (self.bundle / name).read_bytes())

    def assert_unpublished(self):
        self.assertEqual(list((self.root / "destination").iterdir()), [])
        self.assertFalse((self.root / "state/coordinator.json").exists())

    def test_missing_bundle_member(self):
        (self.bundle / adapter.NAMES[-1]).unlink()
        with self.assertRaises(FileNotFoundError):
            adapter.install(self.root, self.bundle)
        self.assert_unpublished()

    def test_oversized_bundle_member(self):
        (self.bundle / adapter.NAMES[-1]).write_bytes(b"x" * 1048577)
        with self.assertRaisesRegex(ValueError, "Oversized"):
            adapter.install(self.root, self.bundle)
        self.assert_unpublished()

    def test_public_bundle_member(self):
        (self.bundle / adapter.NAMES[-1]).chmod(0o644)
        with self.assertRaisesRegex(ValueError, "Untrusted"):
            adapter.install(self.root, self.bundle)
        self.assert_unpublished()

    def test_hardlinked_bundle_member(self):
        os.link(self.bundle / adapter.NAMES[-1], self.bundle / "alias")
        with self.assertRaisesRegex(ValueError, "Untrusted"):
            adapter.install(self.root, self.bundle)
        self.assert_unpublished()

    def test_symlink_bundle_member(self):
        p = self.bundle / adapter.NAMES[-1]
        p.unlink()
        p.symlink_to(self.bundle / adapter.NAMES[0])
        with self.assertRaises(OSError):
            adapter.install(self.root, self.bundle)
        self.assert_unpublished()

    def test_nested_bundle_rejected(self):
        with self.assertRaisesRegex(ValueError, "separate"):
            adapter.install(self.root, self.root / "state")
        self.assert_unpublished()

class ResumeAdapterTests(unittest.TestCase):
    def test_host_resume_order(self):
        from unittest.mock import Mock, call
        host = Mock()
        host.has_journal.return_value = True
        self.assertEqual(adapter.HostResumeAdapter(host).resume(), "verified")
        self.assertEqual(host.mock_calls, [call.has_journal(), call.provision(resume=True), call.verify()])

    def test_host_missing_journal(self):
        from unittest.mock import Mock
        host = Mock()
        host.has_journal.return_value = False
        with self.assertRaises(ValueError):
            adapter.HostResumeAdapter(host).resume()
        host.provision.assert_not_called()

    def test_host_resume_failure_propagates(self):
        from unittest.mock import Mock
        host = Mock()
        host.provision.side_effect = OSError("fixture")
        with self.assertRaises(OSError):
            adapter.HostResumeAdapter(host).resume()
        host.verify.assert_not_called()

    def test_database_missing_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                adapter.DatabaseResumeAdapter(tmp, "snapshot.db").resume()

    def test_database_invalid_snapshot_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "snapshot.db"
            p.write_bytes(b"invalid fixture")
            p.chmod(0o600)
            with self.assertRaises(adapter.sqlite3.Error):
                adapter.DatabaseResumeAdapter(tmp, p.name).resume()
            self.assertEqual(p.read_bytes(), b"invalid fixture")

    def test_database_valid_snapshot_read_only(self):
        import runpy
        contract = runpy.run_path(str(SCRIPT.with_name("sqlite-restore.py")))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "snapshot.db"
            with adapter.sqlite3.connect(p) as db:
                db.execute("CREATE TABLE alembic_version(version_num TEXT)")
                db.execute("INSERT INTO alembic_version VALUES (?)", (contract["REVISION"],))
                for name, columns in contract["REQUIRED"].items():
                    db.execute("CREATE TABLE " + name + "(" + ",".join(sorted(columns)) + ")")
            db.close()
            p.chmod(0o600)
            before = p.read_bytes()
            self.assertEqual(adapter.DatabaseResumeAdapter(tmp, p.name).resume(), "verified")
            self.assertEqual(p.read_bytes(), before)

class QualificationTests(unittest.TestCase):
    setUp = AdapterTests.setUp
    def test_qualification_order(self):
        from unittest.mock import Mock, call
        resources = Mock()
        adapter.install(self.root, self.bundle)
        self.assertEqual(adapter.qualify_recovery(self.root, host=resources.host, database=resources.database), "verified")
        self.assertEqual(resources.mock_calls, [call.host.verify(), call.database.resume()])

    def test_no_decision_no_resource_effect(self):
        from unittest.mock import Mock
        resources = Mock()
        self.assertEqual(adapter.qualify_recovery(self.root, host=resources.host, database=resources.database), "none")
        self.assertEqual(resources.mock_calls, [])

    def test_failed_prerequisite_preserves_commit(self):
        from unittest.mock import Mock
        host = Mock()
        host.verify.side_effect = ValueError("fixture")
        adapter.install(self.root, self.bundle)
        with self.assertRaises(ValueError):
            adapter.qualify_recovery(self.root, host=host)
        self.assertEqual(adapter.recover(self.root), "committed")

if __name__ == "__main__":
    unittest.main()
