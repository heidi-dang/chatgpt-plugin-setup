import importlib.util
import os
import select
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / "oneclick/global-installer-lock.py"
spec = importlib.util.spec_from_file_location("global_lock", path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock = Path(tmp.name) / "lock"
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(mod.KEY, None)

    def child(self, code):
        return [sys.executable, "-c", "import runpy, pathlib, os; m=runpy.run_path(" + repr(str(path)) + "); p=pathlib.Path(" + repr(str(self.lock)) + "); " + code]

    def test_inherited_descriptor(self):
        self.assertEqual(mod.run(self.child("with_lock=m['locked']; exec('with with_lock(p): pass')"), self.lock), 0)

    def test_independent_process_refused(self):
        with mod.locked(self.lock):
            result = subprocess.run(self.child("exec("+repr("try:\n with m[\"locked\"](p): pass\nexcept BlockingIOError: raise SystemExit(75)")+")"))
            self.assertEqual(result.returncode, 75)

    def test_release_after_child_failure(self):
        self.assertEqual(mod.run([sys.executable, "-c", "raise SystemExit(9)"], self.lock), 9)
        with mod.locked(self.lock):
            pass

    def test_lock_released_after_process_death(self):
        code = 'exec(' + repr("with m['locked'](p):\n print('ready', flush=True)\n import sys; sys.stdin.read()") + ')'
        with subprocess.Popen(self.child(code), stdout=subprocess.PIPE, stdin=subprocess.PIPE, text=True) as proc:
            try:
                self.assertTrue(select.select([proc.stdout], [], [], 10)[0])
                self.assertEqual(proc.stdout.readline().strip(), "ready")
                with self.assertRaises(BlockingIOError):
                    with mod.locked(self.lock):
                        pass
            finally:
                proc.kill()
                proc.wait(timeout=10)
            self.assertEqual(proc.returncode, -9)
        with mod.locked(self.lock):
            pass

    def test_symlink_refused(self):
        target = self.lock.with_name("foreign")
        target.write_text("keep")
        self.lock.symlink_to(target)
        with self.assertRaises(OSError):
            with mod.locked(self.lock):
                pass
        self.assertEqual(target.read_text(), "keep")

    def test_bad_inherited_descriptor(self):
        os.environ[mod.KEY] = "99999"
        with self.assertRaises(OSError):
            with mod.locked(self.lock):
                pass

if __name__ == "__main__":
    unittest.main()

