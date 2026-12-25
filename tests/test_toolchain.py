import importlib.util
import io
import pathlib
import tarfile
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("extract", pathlib.Path(__file__).resolve().parents[1] / "oneclick/extract-toolchain.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class ExtractionTests(unittest.TestCase):
    def fixture(self, entries, expected_error=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            archive = root / "test.tar"
            dest = root / "dest"
            dest.mkdir()
            with tarfile.open(archive, "w") as tf:
                for name, link in entries:
                    m = tarfile.TarInfo(name)
                    if link is not None:
                        m.type = tarfile.SYMTYPE
                        m.linkname = link
                        tf.addfile(m)
                    else:
                        m.size = 3
                        tf.addfile(m, io.BytesIO(b"abc"))
            if expected_error:
                with self.assertRaises(ValueError):
                    mod.extract(archive, dest)
            else:
                mod.extract(archive, dest)
                self.assertEqual((dest / "bin/node").read_bytes(), b"abc")
            self.assertFalse((root / "escape").exists())

    def test_valid(self):
        self.fixture([("root/bin/node", None)])

    def test_traversal(self):
        self.fixture([("root/../../escape", None)], True)

    def test_absolute(self):
        self.fixture([("/escape", None)], True)

    def test_duplicate(self):
        self.fixture([("root/bin/node", None), ("root/bin/node", None)], True)

    def test_symlink_escape(self):
        self.fixture([("root/bin/link", "../../../escape")], True)

if __name__ == "__main__":
    unittest.main()
