import hashlib
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("cache", Path(__file__).resolve().parents[1] / "oneclick/artifact-cache.py")
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)

class CacheTests(unittest.TestCase):
    def test_cold_and_warm(self):
        with tempfile.TemporaryDirectory() as d:
            data = b"artifact"
            digest = hashlib.sha256(data).hexdigest()
            for expected in (False, True):
                fd, hit = cache.acquire(d, io.BytesIO(data), digest, len(data))
                with os.fdopen(fd, "rb") as stream:
                    self.assertEqual(stream.read(), data)
                self.assertEqual(hit, expected)

    def test_corruption_and_poisoning(self):
        with tempfile.TemporaryDirectory() as d:
            digest = hashlib.sha256(b"good").hexdigest()
            with self.assertRaises(ValueError):
                cache.acquire(d, io.BytesIO(b"evil"), digest, 4)
            self.assertFalse((Path(d)/digest).exists())
            (Path(d)/digest).symlink_to("/dev/null")
            with self.assertRaises(OSError):
                cache.acquire(d, io.BytesIO(b"good"), digest, 4)

    def test_size_and_path(self):
        with tempfile.TemporaryDirectory() as d:
            for digest, size in (("../bad", 1), ("a"*64, -1)):
                with self.assertRaises(ValueError):
                    cache.acquire(d, io.BytesIO(b"x"), digest, size)

    def test_concurrent_publication(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        barrier = threading.Barrier(2)
        data = b"concurrent"
        digest = hashlib.sha256(data).hexdigest()
        class Source(io.BytesIO):
            def read(self, n=-1):
                if self.tell() == 0:
                    barrier.wait(timeout=5)
                return super().read(n)
        with tempfile.TemporaryDirectory() as d:
            def run(_):
                fd, hit = cache.acquire(d, Source(data), digest, len(data))
                with os.fdopen(fd,"rb") as stream:
                    return stream.read()
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(list(pool.map(run,range(2))),[data,data])
