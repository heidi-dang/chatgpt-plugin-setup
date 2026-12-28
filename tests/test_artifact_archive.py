import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
spec = importlib.util.spec_from_file_location("archive", Path(__file__).resolve().parents[1]/"oneclick/artifact-archive.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
class ArchiveTests(unittest.TestCase):
    def test_reproducibility(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            root = p/"source"
            root.mkdir()
            (root/"file").write_bytes(b"hello")
            a.pack(root,p/"one")
            a.pack(root,p/"two")
            self.assertEqual((p/"one").read_bytes(),(p/"two").read_bytes())
            with (p/"one").open("rb") as f:
                self.assertEqual(a.extract(f,p/"out",5),5)
            self.assertEqual((p/"out/file").read_bytes(),b"hello")
    def test_malicious(self):
        with tempfile.TemporaryDirectory() as d:
            for i,(name,kind,limit) in enumerate([("../escape",tarfile.REGTYPE,10),("/absolute",tarfile.REGTYPE,10),("link",tarfile.SYMTYPE,10),("hard",tarfile.LNKTYPE,10),("large",tarfile.REGTYPE,0)]):
                buf=io.BytesIO()
                with tarfile.open(fileobj=buf,mode="w:gz") as t:
                    e=tarfile.TarInfo(name)
                    e.type=kind
                    e.size=1 if kind==tarfile.REGTYPE else 0
                    t.addfile(e,io.BytesIO(b"x"))
                buf.seek(0)
                with self.assertRaises(ValueError):
                    a.extract(buf,Path(d)/str(i),limit)

    def test_implicit_directories_count_toward_entry_limit(self):
        with tempfile.TemporaryDirectory() as d:
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as t:
                entry = tarfile.TarInfo("one/two/three/file")
                entry.size = 1
                t.addfile(entry, io.BytesIO(b"x"))
            buf.seek(0)
            target = Path(d) / "limited"
            with self.assertRaisesRegex(ValueError, "Archive limit exceeded"):
                a.extract(buf, target, 10, max_entries=3)
            self.assertEqual(list(target.iterdir()), [])

    def test_overlong_path_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as d:
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as t:
                entry = tarfile.TarInfo(("a" * 200 + "/") * 21 + "file")
                entry.size = 1
                t.addfile(entry, io.BytesIO(b"x"))
            buf.seek(0)
            target = Path(d) / "limited"
            with self.assertRaisesRegex(ValueError, "Archive limit exceeded"):
                a.extract(buf, target, 10)
            self.assertEqual(list(target.iterdir()), [])

    def test_explicit_directory_does_not_double_count_implicit_directory(self):
        with tempfile.TemporaryDirectory() as d:
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as t:
                entry = tarfile.TarInfo("nested/file")
                entry.size = 1
                t.addfile(entry, io.BytesIO(b"x"))
                directory = tarfile.TarInfo("nested")
                directory.type = tarfile.DIRTYPE
                t.addfile(directory)
            buf.seek(0)
            target = Path(d) / "limited"
            self.assertEqual(a.extract(buf, target, 10, max_entries=2), 1)
            self.assertEqual((target / "nested/file").read_bytes(), b"x")

    def test_duplicate_and_symlink_parent(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            buf=io.BytesIO()
            with tarfile.open(fileobj=buf,mode="w:gz") as t:
                for name in ("nested/file","nested/file"):
                    e=tarfile.TarInfo(name)
                    e.size=1
                    t.addfile(e,io.BytesIO(b"x"))
            buf.seek(0)
            with self.assertRaisesRegex(ValueError,"duplicate"):
                a.extract(buf,root/"out",10)
            self.assertEqual((root/"out/nested/file").read_bytes(),b"x")
            stage=root/"stage"
            stage.mkdir()
            (stage/"nested").symlink_to(root/"out",target_is_directory=True)
            fd=__import__("os").open(stage,__import__("os").O_DIRECTORY)
            try:
                buf.seek(0)
                with self.assertRaises(OSError):
                    a._extract_at(buf,fd,10,100)
            finally:
                __import__("os").close(fd)
