"""Shard planning and terminal process lifecycle regression."""
import importlib.util
import pathlib
import sys
import tempfile
import time
import unittest
BASE = pathlib.Path(__file__).resolve().parents[1] / "oneclick"
spec = importlib.util.spec_from_file_location("shards", BASE / "backend-test-shards.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class ShardTests(unittest.TestCase):
    def test_partition_preserves_complete_collection_and_file_affinity(self):
        items = ["tests/test_b.py::test_c", "tests/test_a.py::test_a[1]",
                 "tests/test_a.py::test_a[2]", "tests/test_c.py::test_d"]
        result = mod.partition(items, 2)
        self.assertEqual(sorted(sum(result, [])), sorted(items))
        self.assertTrue(any(set(items[1:3]) <= set(group) for group in result))
        self.assertEqual(result, mod.partition(list(reversed(items)), 2))

    def test_invalid_or_duplicate_node_ids_rejected(self):
        for items in ([], ["../test.py::test_a"], ["/tmp/test.py::test_a"],
                      ["tests/test.py::test_a"] * 2, ["tests/test.py"]):
            with self.subTest(items=items), self.assertRaises(ValueError):
                mod.partition(items, 2)

    def test_collection_check_never_accepts_missing_or_extra_tests(self):
        expected = ["tests/test_b.py::test_x", "tests/test_a.py::test_y"]
        self.assertEqual(mod.validate_collection(list(reversed(expected))), sorted(expected))
        for actual in (expected[:-1], expected + ["tests/test_c.py::test_z"]):
            with self.assertRaises(ValueError):
                mod.verify_collection(expected, actual)

    def test_workers_record_nonzero_and_bound_stalled_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp)
            env = None
            commands = [([sys.executable, "-c", "print('first'); raise SystemExit(7)"], path, env, path/"a.log"),
                        ([sys.executable, "-c", "print('second')"], path, env, path/"b.log")]
            self.assertEqual(mod.run_workers(commands, 10), [7, 0])
            start = time.monotonic()
            with self.assertRaises(TimeoutError):
                mod.run_workers([([sys.executable, "-c", "import time; time.sleep(60)"], path, env, path/"stall.log")], .15)
            self.assertLess(time.monotonic()-start, 4)

if __name__ == "__main__":
    unittest.main()
