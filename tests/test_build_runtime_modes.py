"""Private UV extraction modes must never prevent a valid seal or escape staging."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / "oneclick/normalize-build-runtime-modes.py"

class BuildRuntimeModesTests(unittest.TestCase):
    def fixture(self, root):
        stage = root / "stage"
        stage.mkdir(mode=0o700)
        for name in ("computer", "computer/.venv", "computer/.venv/lib", "python-runtime"):
            (stage / name).mkdir(parents=True, mode=0o700)
        return stage

    def run_helper(self, stage):
        return subprocess.run([sys.executable, "-I", str(HELPER), str(stage)],
                              capture_output=True, text=True)

    def test_private_uv_copies_and_locks_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = self.fixture(root)
            wheel = stage / "computer/.venv/lib/dependency.py"
            lock = stage / "python-runtime/.lock"
            external = root / "external"
            unrelated = stage / "unrelated"
            for file, mode in ((wheel, 0o664), (lock, 0o666), (external, 0o666),
                               (unrelated, 0o666)):
                file.write_bytes(b"unchanged")
                file.chmod(mode)
            (wheel.parent / "link").symlink_to(external)
            result = self.run_helper(stage)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(wheel.stat().st_mode & 0o777, 0o644)
            self.assertEqual(lock.stat().st_mode & 0o777, 0o644)
            self.assertEqual(external.stat().st_mode & 0o777, 0o666)
            self.assertEqual(unrelated.stat().st_mode & 0o777, 0o666)
            self.assertEqual(wheel.read_bytes(), b"unchanged")
            self.assertEqual(self.run_helper(stage).returncode, 0)

    def test_refuses_public_stage_and_external_hardlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = self.fixture(root)
            external = root / "external"
            external.write_bytes(b"unchanged")
            external.chmod(0o666)
            link = stage / "computer/.venv/lib/dependency.py"
            os.link(external, link)
            self.assertNotEqual(self.run_helper(stage).returncode, 0)
            self.assertEqual(external.stat().st_mode & 0o777, 0o666)
            link.unlink()
            stage.chmod(0o755)
            self.assertNotEqual(self.run_helper(stage).returncode, 0)

if __name__ == "__main__":
    unittest.main()
