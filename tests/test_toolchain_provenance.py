import importlib.util
import pathlib
import tempfile
import unittest
from unittest import mock
import os
import runpy
import sys
spec = importlib.util.spec_from_file_location("provenance", pathlib.Path(__file__).resolve().parents[1] / "oneclick/toolchain-provenance.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        # Model the private production staging tree regardless of host umask.
        self.addCleanup(os.umask, os.umask(0o077))

    def test_group_writable_tree_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            payload = root / "payload"
            payload.write_text("fixture")
            payload.chmod(0o664)
            with self.assertRaisesRegex(ValueError, "unsafe toolchain permissions"):
                mod.seal(root, ["a"], os.getuid())
            self.assertFalse((root / mod.MARK).exists())
            payload.chmod(0o600)
            root.chmod(0o770)
            with self.assertRaisesRegex(ValueError, "unsafe toolchain permissions"):
                mod.seal(root, ["a"], os.getuid())
            self.assertFalse((root / mod.MARK).exists())

    def test_publication_and_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "staged"
            root.mkdir()
            (root / "node").write_text("fixture")
            mod.seal(root, ["a", "b"], os.getuid())
            dest = root.with_name("published")
            root.rename(dest)
            mod.verify(dest, ["a", "b"], os.getuid())
            with self.assertRaises(ValueError):
                mod.verify(dest, ["a", "c"], os.getuid())
            (dest / "node").write_text("changed")
            with self.assertRaises(ValueError):
                mod.verify(dest, ["a", "b"], os.getuid())

    def test_noreplace_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            source, destination = base / "stage", base / "published"
            source.mkdir()
            (source / "payload").write_text("fixture")
            mod.publish_noreplace(source, destination)
            self.assertFalse(source.exists())
            self.assertEqual((destination / "payload").read_text(), "fixture")
            conflict = base / "conflict"
            conflict.mkdir()
            with self.assertRaises(FileExistsError):
                mod.publish_noreplace(conflict, destination)
            self.assertTrue(conflict.is_dir())
            self.assertEqual((destination / "payload").read_text(), "fixture")

    def test_cross_directory_publication_syncs_both_parents(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            stage = base / "stage"
            stage.mkdir()
            source = stage / "tree"
            source.mkdir()
            destination = base / "published"
            with mock.patch.object(mod, "sync_dir", wraps=mod.sync_dir) as sync:
                mod.publish_noreplace(source, destination)
                self.assertEqual(sync.call_args_list, [mock.call(base), mock.call(stage)])
            self.assertTrue(destination.is_dir())
            self.assertFalse(source.exists())

    def test_recovery_after_publication_sync_failure(self):
        for failed_parent in ("destination", "source"):
            with self.subTest(failed_parent=failed_parent), tempfile.TemporaryDirectory() as tmp:
                base = pathlib.Path(tmp)
                stage = base / "stage"
                stage.mkdir()
                source = stage / "tree"
                source.mkdir()
                (source / "payload").write_text("fixture")
                approved = ["a", "b"]
                mod.seal(source, approved, os.getuid())
                destination = base / "published"
                failing = base if failed_parent == "destination" else stage
                original = mod.sync_dir

                def fail_sync(path):
                    if path == failing:
                        raise OSError("injected parent fsync failure")
                    original(path)

                with mock.patch.object(mod, "sync_dir", side_effect=fail_sync):
                    with self.assertRaises(OSError):
                        mod.publish_noreplace(source, destination)
                self.assertFalse(source.exists())
                self.assertTrue(destination.is_dir())
                mod.verify(destination, approved, os.getuid())
                with mock.patch.object(mod, "sync_dir", side_effect=OSError("persistent failure")):
                    with self.assertRaises(OSError):
                        mod.recover(destination, approved, os.getuid())
                with mock.patch.object(mod, "sync_dir", wraps=original) as sync:
                    mod.recover(destination, approved, os.getuid())
                    self.assertEqual(sync.call_args_list[-1], mock.call(base))
                with mock.patch.object(mod, "sync_dir") as sync:
                    with self.assertRaises(ValueError):
                        mod.recover(destination, ["a", "wrong"], os.getuid())
                    sync.assert_not_called()

    def test_foreign_unsealed_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                mod.verify(tmp, ["a", "b"], os.getuid())

    def test_concurrent_lock_and_foreign_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "lock"
            fd = mod.lock(path, os.getuid())
            try:
                with self.assertRaises(BlockingIOError):
                    mod.lock(path, os.getuid())
            finally:
                os.close(fd)
            os.close(mod.lock(path, os.getuid()))
            path.chmod(0o666)
            with self.assertRaises(ValueError):
                mod.lock(path, os.getuid())

    def test_fifo_and_symlink_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            os.mkfifo(root / "fifo", 0o600)
            with self.assertRaises(ValueError):
                mod.lock(root / "fifo", os.getuid())
            (root / "link").symlink_to(root / "fifo")
            with self.assertRaises(OSError):
                mod.lock(root / "link", os.getuid())

    def test_lock_owner_hardlink_and_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "lock"
            fd = mod.lock(path, os.getuid())
            try:
                with self.assertRaises(ValueError):
                    mod.validate_lock(fd, path, os.getuid() + 1)
                alias = path.with_name("alias")
                os.link(path, alias)
                with self.assertRaises(ValueError):
                    mod.validate_lock(fd, path, os.getuid())
                alias.unlink()
                path.rename(alias)
                path.touch(mode=0o600)
                with self.assertRaises(ValueError):
                    mod.validate_lock(fd, path, os.getuid())
            finally:
                os.close(fd)

    def test_recover_uses_validated_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "payload").write_text("fixture")
            mod.seal(root, ["a"], os.getuid())
            with mock.patch.object(mod, "snapshot", wraps=mod.snapshot) as snapshot:
                mod.recover(root, ["a"], os.getuid())
                snapshot.assert_called_once_with(root, os.getuid())

    def test_locked_install_propagates_global_and_resource_descriptors(self):
        helper = pathlib.Path(mod.__file__).with_name("global-installer-lock.py")
        global_lock = runpy.run_path(str(helper))
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            global_path, resource_path = base / "global", base / "resource"
            script = base / "child.sh"
            script.write_text("""exec "$1" -c '
import fcntl, os, sys
for key, path in zip(("CPTR_INSTALLER_LOCK_FD", "CPTR_TOOLCHAIN_LOCK_FD"), sys.argv[1:]):
    fd = int(os.environ[key])
    actual, expected = os.fstat(fd), os.stat(path)
    assert (actual.st_dev, actual.st_ino) == (expected.st_dev, expected.st_ino)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    other = os.open(path, os.O_RDWR)
    try:
        try:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            raise AssertionError("Independent descriptor acquired a held lock")
    finally:
        os.close(other)
' "$2" "$3"
""")
            original = mod.lock
            argv = [mod.__file__, "locked-install", str(resource_path), str(script), sys.executable, str(global_path), str(resource_path)]
            with mock.patch.dict(os.environ), mock.patch.object(sys, "argv", argv), mock.patch.object(mod, "lock", side_effect=lambda path, uid: original(path, os.getuid())):
                os.environ.pop(global_lock["KEY"], None)
                with global_lock["locked"](global_path) as fd:
                    with self.assertRaises(SystemExit) as exit_status:
                        mod.cli(fd, global_lock["KEY"])
                    self.assertEqual(exit_status.exception.code, 0)
                    with self.assertRaises(BlockingIOError):
                        original(global_path, os.getuid())
                os.close(original(resource_path, os.getuid()))

    def test_unsafe_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "escape").symlink_to("/etc")
            with self.assertRaises(ValueError):
                mod.seal(tmp, [], os.getuid())

if __name__ == "__main__":
    unittest.main()
