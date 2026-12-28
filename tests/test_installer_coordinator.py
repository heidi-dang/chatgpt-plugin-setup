import importlib.util
import os
import runpy
import select
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("installer", Path(__file__).resolve().parents[1] / "oneclick/installer-coordinator.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class Crash(Exception):
    pass

class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.manifest = dict(release="/opt/cptr/releases/test", node="22.1.0", node_digest="a"*64, uv_digest="b"*64)
        self.adapters = {name: Mock() for name in mod.STEPS}

    def tx(self, fault=lambda point: None):
        return mod.Installer(self.state, self.manifest, self.adapters, fault)

    def test_missing_resume(self):
        with self.assertRaises(mod.InstallerError):
            self.tx().run("resume")
        self.assertEqual(self.tx().run("status"), "none")

    def test_fresh_and_verify(self):
        self.assertEqual(self.tx().run("fresh"), "committed")
        self.assertEqual(self.tx().run("verify"), "committed")
        for adapter in self.adapters.values():
            adapter.apply.assert_called_once_with(self.manifest)
        with self.assertRaises(mod.InstallerError):
            self.tx().run("fresh")

    def test_lock_contention(self):
        with self.tx().locked():
            with self.assertRaises(BlockingIOError):
                self.tx().run("fresh")

    def test_manifest_mismatch(self):
        self.tx().run("fresh")
        before = self.tx().path.read_bytes()
        self.manifest["node"] = "22.2.0"
        with self.assertRaises(mod.InstallerError):
            self.tx().run("resume")
        self.assertEqual(self.tx().path.read_bytes(), before)

    def test_release_tuple_mismatch(self):
        self.manifest["release_tuple"] = " ".join(["a"*40, "b"*40, "c"*40])
        self.tx().run("fresh")
        before = self.tx().path.read_bytes()
        self.manifest["release_tuple"] = " ".join(["a"*40, "b"*40, "d"*40])
        with self.assertRaises(mod.InstallerError):
            self.tx().run("resume")
        self.assertEqual(self.tx().path.read_bytes(), before)

    def test_artifact_mismatch_preserves_journal(self):
        self.manifest["release_tuple"] = " ".join(["a"*40, "b"*40, "c"*40])
        self.manifest["artifact_digest"] = "a"*64
        self.tx().run("fresh")
        before = self.tx().path.read_bytes()
        self.manifest["artifact_digest"] = "b"*64
        with self.assertRaises(mod.InstallerError):
            self.tx().run("resume")
        self.assertEqual(self.tx().path.read_bytes(), before)

    def test_invalid_release_tuple(self):
        self.manifest["release_tuple"] = "invalid"
        with self.assertRaises(mod.InstallerError):
            self.tx()

    def test_verify_failure_preserves_commit(self):
        self.tx().run("fresh")
        before = self.tx().path.read_bytes()
        self.adapters["host"].verify.side_effect = ValueError("conflict")
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.tx().run("resume")
        self.assertEqual(self.tx().path.read_bytes(), before)

def add(point):
    def test(self):
        def fault(at):
            if at == point:
                raise Crash(at)
        with self.assertRaises(Crash):
            self.tx(fault).run("fresh")
        self.assertEqual(self.tx().run("resume"), "committed")
        self.assertEqual(self.tx().run("verify"), "committed")
        for name, adapter in self.adapters.items():
            self.assertEqual(adapter.apply.call_count, 2 if point == "after:" + name else 1)
    setattr(Tests, "test_interrupt_" + point.replace(":", "_"), test)

for point in ["intent", "commit", "committed"] + [prefix + ":" + name for name in mod.STEPS for prefix in ("before", "after", "recorded")]:
    add(point)

class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name)
        self.release = self.parent / "release"
        self.release.mkdir()
        self.payload = self.release / "payload"
        self.payload.write_text("original")
        self.digest = runpy.run_path(str(Path(__file__).resolve().parents[1] / "oneclick/installer-resource-adapters.py"))["artifact_digest"]

    def hash(self):
        return self.digest(self.release, os.getuid())

    def test_group_writable_payload_refused(self):
        self.payload.chmod(0o664)
        with self.assertRaisesRegex(ValueError, "Writable release resource"):
            self.hash()

    def test_internal_symlink_binds_target_content(self):
        (self.release / "link").symlink_to("payload")
        before = self.hash()
        self.payload.write_text("changed")
        self.assertNotEqual(self.hash(), before)

    def test_symlink_spelling_is_bound_even_if_target_is_same(self):
        link = self.release / "link"
        link.symlink_to("payload")
        before = self.hash()
        link.unlink()
        link.symlink_to("./payload")
        self.assertEqual(link.resolve(), self.payload)
        self.assertNotEqual(before, self.hash())

    def test_nested_symlink_to_excluded_lock_refused(self):
        lock = self.release / ".prepare.lock"
        lock.touch(mode=0o600)
        nested = self.release / "nested"
        nested.mkdir()
        (nested / "second").symlink_to("../.prepare.lock")
        (self.release / "first").symlink_to("nested/second")
        with self.assertRaisesRegex(ValueError, "excluded"):
            self.hash()

    def test_external_absolute_symlink_refused(self):
        external = self.parent / "other"
        external.write_text("foreign")
        (self.release / "link").symlink_to(external)
        with self.assertRaisesRegex(ValueError, "External"):
            self.hash()

    def test_external_relative_symlink_refused(self):
        (self.release / "link").symlink_to("../outside")
        with self.assertRaisesRegex(ValueError, "External"):
            self.hash()

    def test_replaced_regular_file_is_not_followed_during_hash(self):
        original_lstat = Path.lstat
        outside = self.parent / "foreign"
        outside.write_text("original")
        replaced = False
        def substitute(path, *args, **kwargs):
            nonlocal replaced
            info = original_lstat(path, *args, **kwargs)
            if path == self.payload and not replaced:
                replaced = True
                path.unlink()
                path.symlink_to(outside)
            return info
        with patch.object(Path, "lstat", substitute):
            with self.assertRaises((ValueError, OSError)):
                self.hash()
        self.assertTrue(replaced)

    def test_canonical_digest_matches_existing_serialization(self):
        import hashlib
        import json
        (self.release / "z").write_bytes(b"Z")
        (self.release / "a").mkdir()
        (self.release / "a" / "item").write_bytes(b"I")
        (self.release / "link").symlink_to("payload")
        records = [
            ("a", ["dir", 0o755]),
            ("link", ["link", "payload"]),
            ("payload", ["file", 0o644, hashlib.sha256(b"original").hexdigest()]),
            ("z", ["file", 0o644, hashlib.sha256(b"Z").hexdigest()]),
            ("a/item", ["file", 0o644, hashlib.sha256(b"I").hexdigest()]),
        ]
        expected = hashlib.sha256()
        for name, value in records:
            expected.update(json.dumps([name, value], separators=(",", ":")).encode() + b"\\n")
        self.assertEqual(self.hash(), expected.hexdigest())

    def test_runtime_without_file_digest_keeps_canonical_hash(self):
        import hashlib
        expected = self.hash()
        if not hasattr(hashlib, "file_digest"):
            self.assertEqual(self.hash(), expected)
            return
        implementation = hashlib.file_digest
        del hashlib.file_digest
        try:
            self.assertEqual(self.hash(), expected)
        finally:
            hashlib.file_digest = implementation

    def test_in_place_write_during_hash_is_rejected(self):
        import hashlib
        if not hasattr(hashlib, "file_digest"):
            self.skipTest("file_digest unavailable on system Python")
        original = hashlib.file_digest
        def mutate(stream, algorithm):
            result = original(stream, algorithm)
            self.payload.write_text("changed during hash")
            return result
        with patch.object(hashlib, "file_digest", mutate):
            with self.assertRaisesRegex(ValueError, "changed during hashing"):
                self.hash()

    def test_external_hardlink_refused(self):
        os.link(self.payload, self.parent / "outside")
        with self.assertRaisesRegex(ValueError, "external hardlink"):
            self.hash()

    def test_internal_hardlink_allowed(self):
        os.link(self.payload, self.release / "second")
        self.assertEqual(len(self.hash()), 64)

    def test_generated_lock_and_bundle_do_not_change_binding(self):
        before = self.hash()
        (self.release / "bundle").mkdir()
        (self.release / "bundle" / "generated").write_text("fixture")
        (self.release / ".prepare.lock").touch(mode=0o600)
        self.assertEqual(self.hash(), before)
        (self.release / ".prepare.lock").write_text("unexpected")
        with self.assertRaisesRegex(ValueError, "prepare lock"):
            self.hash()

    def test_link_to_excluded_bundle_refused(self):
        (self.release / "bundle").mkdir()
        (self.release / "bundle" / "generated").write_text("fixture")
        (self.release / "link").symlink_to("bundle/generated")
        with self.assertRaisesRegex(ValueError, "excluded"):
            self.hash()

    def test_excluded_bundle_symlink_refused(self):
        (self.release / "bundle").symlink_to(self.parent, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "excluded bundle"):
            self.hash()


class ProcessDeathTests(unittest.TestCase):
    def test_cross_process_recovery(self):
        # A real SIGKILL at each durable boundary, with file-backed adapters.
        # The parent waits for an explicit readiness marker, not a sleep.
        path = Path(mod.__file__)
        code = """
import os, pathlib, runpy, sys
m = runpy.run_path(sys.argv[1])
root = pathlib.Path(sys.argv[2])
manifest = dict(release="/opt/cptr/releases/test", node="22.1.0", node_digest="a"*64, uv_digest="b"*64)
class A:
    def __init__(self, name): self.path = root / name
    def apply(self, manifest):
        with self.path.open("wb") as out:
            out.write(b"resource")
            out.flush()
            os.fsync(out.fileno())
        m["sync"](root)
    def verify(self, manifest):
        assert self.path.read_bytes() == b"resource"
def fault(point):
    if point == sys.argv[4]:
        print("ready", flush=True)
        sys.stdin.read()
adapters = {name: A(name) for name in m["STEPS"]}
print(m["Installer"](root, manifest, adapters, fault).run(sys.argv[3]))
"""
        for point in ["intent", "commit", "committed"] + [prefix + ":" + name for name in mod.STEPS for prefix in ("before", "after", "recorded")]:
            with self.subTest(point=point), tempfile.TemporaryDirectory() as tmp:
                base = [sys.executable, "-c", code, str(path), tmp]
                with subprocess.Popen(base + ["fresh", point], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
                    try:
                        self.assertTrue(select.select([child.stdout], [], [], 10)[0])
                        self.assertEqual(child.stdout.readline().strip(), "ready")
                        blocked = subprocess.run(base + ["status", ""], capture_output=True, text=True, timeout=10)
                        self.assertNotEqual(blocked.returncode, 0)
                        self.assertIn("BlockingIOError", blocked.stderr)
                    finally:
                        child.kill()
                        child.wait(timeout=10)
                    self.assertEqual(child.returncode, -9)
                journal = Path(tmp) / "installer.json"
                self.assertTrue(journal.is_file())
                for mode in ("resume", "verify"):
                    result = subprocess.run(base + [mode, ""], capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), "committed")
                for name in mod.STEPS:
                    self.assertEqual((Path(tmp) / name).read_bytes(), b"resource")


if __name__ == "__main__":
    unittest.main()

