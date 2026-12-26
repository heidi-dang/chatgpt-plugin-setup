import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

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

if __name__ == "__main__":
    unittest.main()
