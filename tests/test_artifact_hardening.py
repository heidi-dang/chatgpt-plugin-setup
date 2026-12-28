"""Storage, validator, corruption, concurrency, and permission hardening tests."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from artifact_test_support import fixture_acquire, fixture_resume


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).resolve().parents[1] / "oneclick" / (name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


d = load("artifact-download")
r = load("artifact-resume")
c = load("artifact-cache")
m = load("artifact-manifest")


class Response(io.BytesIO):
    def __init__(self, data, status=200, headers=None):
        super().__init__(data)
        self.status = status
        self.headers = headers or {}


def artifact_for(data, url="https://example.invalid/a"):
    return {
        "name": "payload",
        "url": url,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def space(free):
    class Space:
        f_bavail = free
        f_frsize = 1
    return Space()


class ManifestAndCacheCapacityTests(unittest.TestCase):
    def test_manifest_aggregate_and_individual_size_limits(self):
        pins = dict.fromkeys(("backend", "plugin", "extension"), "a" * 40)
        base = {
            "version": 1,
            "platform": "ubuntu-24.04-amd64",
            "sources": pins,
            "qualified": True,
        }
        def manifest(artifacts):
            return json.dumps({**base, "artifacts": artifacts}).encode()

        def entry(name, size):
            return {
                "name": name,
                "sha256": "b" * 64,
                "size": size,
                "url": "https://example.invalid/" + name,
            }

        too_large = entry("sbom.json", 8 * 1024**3 + 1)
        with self.assertRaisesRegex(ValueError, "Invalid size"):
            m.validate(manifest([too_large, entry("qualification.json", 1)]),
                       base["platform"], pins)
        aggregate = [
            entry("sbom.json", 8 * 1024**3),
            entry("qualification.json", 8 * 1024**3),
            entry("third.bin", 1),
        ]
        with self.assertRaisesRegex(ValueError, "Aggregate artifact size"):
            m.validate(manifest(aggregate), base["platform"], pins)

    def test_acquire_all_reserves_aggregate_space_before_network(self):
        blobs = {
            "0": b"0123456789",
            "1": b"abcdefghij",
        }
        artifacts = [artifact_for(data, f"https://example.invalid/{key}")
                     for key, data in blobs.items()]
        calls = []
        class Opener:
            def open(self, request, timeout):
                key = request.full_url.rsplit("/", 1)[-1]
                self.calls = getattr(self, "calls", 0)
                return Response(blobs[key])
        with tempfile.TemporaryDirectory() as root:
            # Each artifact alone needs 20 bytes (partial + cache copy); 30 fits
            # one but not the aggregate 40.
            with patch.object(d.os, "fstatvfs", return_value=space(30)):
                with self.assertRaisesRegex(ValueError, "Insufficient cache disk space"):
                    fixture_acquire(d, root, {"artifacts": artifacts}, workers=2, opener=Opener())
            self.assertEqual(calls, [])
            self.assertEqual(list(Path(root).iterdir()), [])
            with patch.object(d.os, "fstatvfs", return_value=space(40)):
                result = fixture_acquire(d, root, {"artifacts": artifacts}, workers=2, opener=Opener())
            self.assertEqual(len(result), 2)
            self.assertEqual(sum(item["bytes_received"] for item in result), 20)

    def test_acquire_all_accounts_for_existing_durable_partial(self):
        data = b"0123456789"
        artifact = artifact_for(data)
        with tempfile.TemporaryDirectory() as root:
            partial = Path(root) / (".partial-" + artifact["sha256"])
            partial.write_bytes(data[:5])
            partial.chmod(0o600)
            # Remaining 5 transfer bytes plus 10 cache bytes fit exactly in 15.
            with patch.object(d.os, "fstatvfs", return_value=space(14)):
                with self.assertRaisesRegex(ValueError, "Insufficient cache disk space"):
                    fixture_acquire(d, root, {"artifacts": [artifact]}, opener=object())
            with patch.object(d.os, "fstatvfs", return_value=space(15)):
                class Opener:
                    def open(self, request, timeout):
                        self.range = request.get_header("Range")
                        return Response(data[5:], 206, {
                            "Content-Range": f"bytes 5-{len(data)-1}/{len(data)}",
                            "Content-Length": str(len(data) - 5),
                        })
                opener = Opener()
                result = fixture_acquire(d, root, {"artifacts": [artifact]}, opener=opener)
            self.assertEqual(opener.range, "bytes=5-")
            self.assertEqual(result[0]["bytes_received"], 5)

    def test_sparse_partial_does_not_overstate_reserved_disk(self):
        data = b"a" * (1024 * 1024)
        artifact = artifact_for(data)
        with tempfile.TemporaryDirectory() as root:
            partial = Path(root) / (".partial-" + artifact["sha256"])
            with partial.open("wb") as stream:
                stream.truncate(len(data) // 2)
            partial.chmod(0o600)
            self.assertLess(partial.stat().st_blocks * 512, partial.stat().st_size)
            # An entity change can force a full transfer. A sparse length is
            # not disk capacity available after truncating the old partial.
            with patch.object(d.os, "fstatvfs", return_value=space(len(data) * 3 // 2)):
                with self.assertRaisesRegex(ValueError, "Insufficient cache disk space"):
                    d._reserve_capacity(root, [artifact])
            with patch.object(r.os, "fstatvfs", return_value=space(len(data) * 3 // 2)):
                with self.assertRaisesRegex(ValueError, "Insufficient disk space"):
                    r.resume(root, artifact, None, c, timeout=1)

    def test_cache_capacity_and_incoming_cleanup(self):
        data = b"artifact-data"
        digest = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as root:
            with patch.object(c.os, "fstatvfs", return_value=space(len(data) - 1)):
                with self.assertRaisesRegex(ValueError, "Insufficient cache disk space"):
                    c.acquire(root, io.BytesIO(data), digest, len(data))
            self.assertEqual(list(Path(root).iterdir()), [])
            with self.assertRaisesRegex(ValueError, "Artifact integrity mismatch"):
                c.acquire(root, io.BytesIO(b"x" * len(data)), digest, len(data))
            self.assertEqual(list(Path(root).iterdir()), [])
            self.assertFalse((Path(root) / digest).exists())


class ValidatorAndCorruptionTests(unittest.TestCase):
    def test_url_validators(self):
        base = artifact_for(b"abc")
        for url in (
            "http://example.invalid/a",
            "https://user:pass@example.invalid/a",
            "https://example.invalid/a#fragment",
            "https:///nohost",
            None,
        ):
            with self.subTest(url=url):
                artifact = dict(base, url=url)
                class Opener:
                    def open(self, request, timeout):
                        raise AssertionError("network must not be reached")
                with tempfile.TemporaryDirectory() as root:
                    with self.assertRaises(ValueError):
                        fixture_resume(r, root, artifact, Opener(), c)
        for artifact in (None, dict(base, sha256="bad"), dict(base, size=0),
                         dict(base, size=True)):
            with self.subTest(artifact=artifact), tempfile.TemporaryDirectory() as root:
                with self.assertRaises(ValueError):
                    fixture_resume(r, root, artifact, object(), c)

    def test_cache_hit_refuses_invalid_url_without_mutating_existing_entry(self):
        data=b"verified-cache"
        artifact=artifact_for(data)
        with tempfile.TemporaryDirectory() as root:
            fd,_=c.acquire(root,io.BytesIO(data),artifact["sha256"],len(data))
            os.close(fd)
            artifact["url"]="https://example.invalid/#"
            with self.assertRaisesRegex(ValueError,"Invalid artifact URL"):
                d.acquire_all(root,{"artifacts":[artifact]})
            self.assertEqual((Path(root)/artifact["sha256"]).read_bytes(),data)

    def test_cleanup_refuses_replaced_partial_and_closes_verified_descriptor(self):
        data=b"verified-cache"
        artifact=artifact_for(data)
        class Opener:
            def open(self,request,timeout):
                return Response(data,200,{"Content-Length":str(len(data))})
        with tempfile.TemporaryDirectory() as root:
            partial=Path(root)/(".partial-"+artifact["sha256"])
            original=Path(root)/"preserved-partial"
            fd_holder=[]
            real_acquire=c.acquire
            def replace_after_verified(*args,**kwargs):
                result=real_acquire(*args,**kwargs)
                fd_holder.append(result[0])
                partial.rename(original)
                partial.write_bytes(b"foreign")
                partial.chmod(0o600)
                return result
            with patch.object(c,"acquire",side_effect=replace_after_verified):
                with self.assertRaisesRegex(ValueError,"Partial resource changed"):
                    fixture_resume(r,root,artifact,Opener(),c)
            self.assertEqual(partial.read_bytes(),b"foreign")
            self.assertEqual(original.read_bytes(),data)
            self.assertEqual((Path(root)/artifact["sha256"]).read_bytes(),data)
            with self.assertRaises(OSError):
                os.fstat(fd_holder[0])

    def test_entity_validators(self):
        data = b"abcdef"
        artifact = artifact_for(data)
        cases = [
            ({"Content-Encoding": "gzip"}, "Unexpected encoding"),
            ({"Content-Length": "abc"}, "Invalid Content-Length"),
            ({"Content-Length": "2"}, "Invalid Content-Length"),
            ({"Content-Length": "7"}, "Oversized response"),
        ]
        for headers, message in cases:
            with self.subTest(headers=headers), tempfile.TemporaryDirectory() as root:
                body = data + (b"x" if headers.get("Content-Length") == "7" else b"")
                if message == "Invalid Content-Length" and headers.get("Content-Length") == "2":
                    body = b"ab"
                class Opener:
                    def open(self, request, timeout):
                        return Response(body, 200, headers)
                with self.assertRaisesRegex(ValueError, message):
                    fixture_resume(r, root, artifact, Opener(), c)
                self.assertFalse((Path(root) / artifact["sha256"]).exists())

    def test_etag_change_and_if_range_restart(self):
        data = b"abcdef"
        artifact = artifact_for(data)
        with tempfile.TemporaryDirectory() as root:
            partial = Path(root) / (".partial-" + artifact["sha256"])
            partial.write_bytes(b"abc")
            partial.chmod(0o600)
            etag = Path(root) / (".partial-" + artifact["sha256"] + ".etag")
            etag.write_text('"old"')
            etag.chmod(0o600)
            class Changed:
                def open(self, request, timeout):
                    self.if_range = request.get_header("If-range")
                    return Response(b"def", 206, {
                        "Content-Range": "bytes 3-5/6",
                        "ETag": '"new"',
                        "Content-Length": "3",
                    })
            opener = Changed()
            with self.assertRaisesRegex(ValueError, "ETag changed during resume"):
                fixture_resume(r, root, artifact, opener, c)
            self.assertEqual(opener.if_range, '"old"')
            self.assertFalse((Path(root) / artifact["sha256"]).exists())

        # If-Range mismatch represented as a fresh 200 restarts the partial.
        with tempfile.TemporaryDirectory() as root:
            data = b"UVWXYZ"
            artifact = artifact_for(data)
            partial = Path(root) / (".partial-" + artifact["sha256"])
            partial.write_bytes(b"abc")
            partial.chmod(0o600)
            etag = Path(root) / (".partial-" + artifact["sha256"] + ".etag")
            etag.write_text('"old"')
            etag.chmod(0o600)
            class Restart:
                def open(self, request, timeout):
                    self.headers = dict(request.header_items())
                    return Response(data, 200, {
                        "Content-Length": str(len(data)),
                        "ETag": '"new"',
                    })
            opener = Restart()
            fd, hit = fixture_resume(r, root, artifact, opener, c)
            with os.fdopen(fd, "rb") as stream:
                self.assertEqual(stream.read(), data)
            self.assertEqual(opener.headers.get("If-range"), '"old"')
            self.assertEqual((Path(root) / artifact["sha256"]).read_bytes(), data)

    def test_corrupt_partial_retries_and_persistent_corruption_fails_closed(self):
        data = b"abcdef"
        artifact = artifact_for(data)
        with tempfile.TemporaryDirectory() as root:
            partial = Path(root) / (".partial-" + artifact["sha256"])
            partial.write_bytes(b"abcxyz")
            partial.chmod(0o600)
            class Opener:
                def open(self, request, timeout):
                    self.range = request.get_header("Range")
                    return Response(data, 200, {"Content-Length": str(len(data))})
            opener = Opener()
            fd, hit, received = fixture_resume(r, root, artifact, opener, c, metrics=True)
            with os.fdopen(fd, "rb") as stream:
                self.assertEqual(stream.read(), data)
            self.assertFalse(hit)
            self.assertEqual(received, len(data))
            self.assertIsNone(opener.range)
            self.assertFalse(partial.exists())
        with tempfile.TemporaryDirectory() as root:
            partial = Path(root) / (".partial-" + artifact["sha256"])
            partial.write_bytes(b"zzzzzz")
            partial.chmod(0o600)
            class Bad:
                def open(self, request, timeout):
                    return Response(b"zzzzzz", 200, {"Content-Length": "6"})
            with self.assertRaisesRegex(ValueError, "Artifact integrity mismatch"):
                fixture_resume(r, root, artifact, Bad(), c)
            self.assertFalse((Path(root) / artifact["sha256"]).exists())

    def test_partial_lock_contention_fails_closed(self):
        import fcntl
        data = b"abcdef"
        artifact = artifact_for(data)
        with tempfile.TemporaryDirectory() as root:
            partial = Path(root) / (".partial-" + artifact["sha256"])
            partial.write_bytes(b"")
            partial.chmod(0o600)
            with partial.open("r+b") as held:
                fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                class Fast:
                    def open(self, request, timeout):
                        return Response(data, 200, {"Content-Length": "6"})
                with self.assertRaisesRegex(ValueError, "Partial file is locked"):
                    fixture_resume(r, root, artifact, Fast(), c)
            self.assertFalse((Path(root) / artifact["sha256"]).exists())


class RuntimePermissionTests(unittest.TestCase):
    def test_directory_and_partial_permission_checks(self):
        data = b"abcdef"
        artifact = artifact_for(data)
        class Opener:
            def open(self, request, timeout):
                return Response(data, 200, {"Content-Length": "6"})
        with tempfile.TemporaryDirectory() as root:
            os.chmod(root, 0o755)
            with self.assertRaisesRegex(ValueError, "Unsafe partial directory"):
                fixture_resume(r, root, artifact, Opener(), c)
            with self.assertRaisesRegex(ValueError, "Cache directory must be private"):
                c.acquire(root, io.BytesIO(data), artifact["sha256"], len(data))
            with self.assertRaisesRegex(ValueError, "Cache directory must be private"):
                fixture_acquire(d, root, {"artifacts": [artifact]}, opener=Opener())
        with tempfile.TemporaryDirectory() as root:
            partial = Path(root) / (".partial-" + artifact["sha256"])
            partial.write_bytes(b"")
            partial.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "Unsafe partial file"):
                fixture_resume(r, root, artifact, Opener(), c)
        with tempfile.TemporaryDirectory() as root:
            partial = Path(root) / (".partial-" + artifact["sha256"])
            partial.symlink_to("/dev/null")
            with self.assertRaises(OSError):
                fixture_resume(r, root, artifact, Opener(), c)
        with tempfile.TemporaryDirectory() as root:
            digest = hashlib.sha256(data).hexdigest()
            entry = Path(root) / digest
            entry.write_bytes(data)
            entry.chmod(0o600)  # cache entries must not be writable
            with self.assertRaisesRegex(ValueError, "Unsafe cache entry"):
                c.acquire(root, io.BytesIO(data), digest, len(data))
        with tempfile.TemporaryDirectory() as root:
            digest = hashlib.sha256(data).hexdigest()
            (Path(root) / digest).symlink_to("/dev/null")
            with self.assertRaises(OSError):
                c.acquire(root, io.BytesIO(data), digest, len(data))


if __name__ == "__main__":
    unittest.main()
