import importlib.util
import pathlib
import tempfile
import unittest
import os
spec = importlib.util.spec_from_file_location("provenance", pathlib.Path(__file__).resolve().parents[1] / "oneclick/toolchain-provenance.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class ProvenanceTests(unittest.TestCase):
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

    def test_foreign_unsealed_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                mod.verify(tmp, ["a", "b"], os.getuid())

    def test_unsafe_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "escape").symlink_to("/etc")
            with self.assertRaises(ValueError):
                mod.seal(tmp, [], os.getuid())

if __name__ == "__main__":
    unittest.main()
