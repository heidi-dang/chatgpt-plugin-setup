import pathlib
import shutil
import subprocess
import tempfile
import unittest

HARNESS = pathlib.Path(__file__).with_name("replit-qualification.sh")

class Qualification(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        (self.root / "tests").mkdir()
        shutil.copyfile(HARNESS, self.root / "tests/replit-qualification.sh")
        self.check = self.root / "tests/development-checks.sh"
        self.check.write_text("exit 0\n")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
        self.sha = self.git("rev-parse", "HEAD").stdout.strip()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, text=True, capture_output=True)

    def run_harness(self, *args):
        return subprocess.run(["bash", "tests/replit-qualification.sh", *args], cwd=self.root, text=True, capture_output=True)

    def change_check(self, content):
        self.check.write_text(content)
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "change")
        self.sha = self.git("rev-parse", "HEAD").stdout.strip()

    def test_arguments_and_revision(self):
        self.assertEqual(self.run_harness().returncode, 64)
        self.assertEqual(self.run_harness("0"*40).returncode, 65)

    def test_dirty(self):
        (self.root / "untracked").touch()
        self.assertEqual(self.run_harness(self.sha).returncode, 65)

    def test_failure(self):
        self.change_check("exit 42\n")
        result = self.run_harness(self.sha)
        self.assertEqual(result.returncode, 42)
        self.assertNotIn("PASS offline regression", result.stdout)

    def test_reserved_status(self):
        self.change_check("exit 78\n")
        result = self.run_harness(self.sha)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("PASS offline regression", result.stdout)

    def test_tracked_dirty(self):
        self.check.write_text("exit 1\n")
        self.assertEqual(self.run_harness(self.sha).returncode, 65)

    def test_changed_during_run(self):
        self.change_check("touch unexpected\n")
        self.assertEqual(self.run_harness(self.sha).returncode, 65)

    def test_incomplete(self):
        result = self.run_harness(self.sha)
        self.assertEqual(result.returncode, 78, result.stderr)
        self.assertIn("AVAILABLE python3", result.stdout)
        self.assertIn("PASS offline regression", result.stdout)
        self.assertIn("NOT_RUN privileged", result.stdout)
        self.assertIn("INCOMPLETE full qualification", result.stdout)

if __name__ == "__main__":
    unittest.main()
