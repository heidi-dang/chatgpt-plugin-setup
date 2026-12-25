import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("coordinator", Path(__file__).resolve().parents[1] / "oneclick/transaction-coordinator.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class Crash(BaseException):
    pass

class CoordinatorTests(unittest.TestCase):
    def scenario(self, point, expected):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for p in ("state", "destination", "state/child-0", "state/child-1"):
                (root / p).mkdir(mode=0o700)
            def fault(at):
                if at == point:
                    raise Crash(at)
            with self.assertRaises(Crash):
                mod.Coordinator(root, ("a", "b"), fault).begin({"a": b"A", "b": b"B"})
            tx = mod.Coordinator(root, ("a", "b"))
            self.assertEqual(tx.recover(), expected)
            self.assertEqual(tx.recover(), expected)
            for n, data in (("a", b"A"), ("b", b"B")):
                target = root / "destination" / n
                if expected == "committed":
                    self.assertEqual(target.read_bytes(), data)
                else:
                    self.assertFalse(target.exists())

def add(point, expected):
    def test(self):
        self.scenario(point, expected)
    setattr(CoordinatorTests, "test_" + point.replace(":", "_").replace("-", "_"), test)

for i in range(2):
    for p in ("after_journal:planned", "after_journal:publishing", "after_stage", "after_journal:published", "after_publish"):
        add(str(i) + ":" + p, "rolled-back")
    for p in ("after_journal:committing", "after_journal:committed"):
        add(str(i) + ":" + p, "committed")
add("global:applying", "rolled-back")
add("global:commit", "committed")
add("global:committed", "committed")

if __name__ == "__main__":
    unittest.main()
