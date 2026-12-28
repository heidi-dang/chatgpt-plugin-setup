import importlib.util
import os
import pathlib
import tempfile
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location(
    "staging_cleanup", pathlib.Path(__file__).resolve().parents[1] / "oneclick/cleanup-toolchain-staging.py"
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class StagingCleanupTests(unittest.TestCase):
    def fixture(self, parent):
        stage = pathlib.Path(parent) / ".cptr-toolchain.test"
        stage.mkdir(mode=0o700)
        (stage / "payload").write_text("owned")
        s = stage.stat()
        return stage, f"{s.st_dev}:{s.st_ino}"

    def test_durable_success(self):
        with tempfile.TemporaryDirectory() as root:
            stage, identity = self.fixture(root)
            with mock.patch.object(mod.os, "fsync", wraps=os.fsync) as sync:
                mod.cleanup(stage, identity, os.getuid())
                sync.assert_called_once()
            self.assertFalse(stage.exists())

    def test_parent_fsync_failure_propagates(self):
        with tempfile.TemporaryDirectory() as root:
            stage, identity = self.fixture(root)
            with mock.patch.object(mod.os, "fsync", side_effect=OSError("injected fsync failure")):
                with self.assertRaisesRegex(OSError, "injected fsync failure"):
                    mod.cleanup(stage, identity, os.getuid())
            self.assertFalse(stage.exists())

    def test_wrong_identity_never_removes(self):
        with tempfile.TemporaryDirectory() as root:
            stage, identity = self.fixture(root)
            with self.assertRaises(ValueError):
                mod.cleanup(stage, "0:0", os.getuid())
            self.assertTrue((stage / "payload").exists())
            mod.cleanup(stage, identity, os.getuid())

    def test_nested_mount_never_removes(self):
        with tempfile.TemporaryDirectory() as root:
            stage, identity = self.fixture(root)
            with mock.patch.object(mod, "mounts", return_value=["/", str(stage / "nested")]):
                with self.assertRaisesRegex(ValueError, "mount present"):
                    mod.cleanup(stage, identity, os.getuid())
            self.assertTrue((stage / "payload").exists())

    def test_mount_enumeration_error_never_removes(self):
        with tempfile.TemporaryDirectory() as root:
            stage, identity = self.fixture(root)
            with mock.patch.object(mod, "mounts", side_effect=OSError("injected mountinfo failure")):
                with self.assertRaises(OSError):
                    mod.cleanup(stage, identity, os.getuid())
            self.assertTrue((stage / "payload").exists())

    def test_foreign_entry_never_removes(self):
        with tempfile.TemporaryDirectory() as root:
            stage, identity = self.fixture(root)
            real_lstat = pathlib.Path.lstat
            def modified_lstat(p):
                result = real_lstat(p)
                if p.name == "payload":
                    return type("FakeStat", (), {"st_uid": os.getuid() + 1})()
                return result
            with mock.patch.object(pathlib.Path, "lstat", modified_lstat):
                with self.assertRaisesRegex(ValueError, "foreign staging entry"):
                    mod.cleanup(stage, identity, os.getuid())
            self.assertTrue((stage / "payload").exists())

    def test_untrusted_parent_and_symlink_stage_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            stage, identity = self.fixture(root)
            parent = pathlib.Path(root)
            parent.chmod(0o777)
            try:
                with self.assertRaises(ValueError):
                    mod.cleanup(stage, identity, os.getuid())
            finally:
                parent.chmod(0o700)
            link = parent / ".cptr-toolchain.link"
            link.symlink_to(stage, target_is_directory=True)
            with self.assertRaises(ValueError):
                mod.cleanup(link, identity, os.getuid())
            self.assertTrue((stage / "payload").exists())

if __name__ == "__main__":
    unittest.main()
