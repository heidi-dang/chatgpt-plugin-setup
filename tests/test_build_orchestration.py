import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

BASE = Path(__file__).resolve().parents[1] / "oneclick"


class BuildOrchestrationTests(unittest.TestCase):
    def test_wrapper_death_records_interruption_and_identity(self):
        import signal
        import time
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            status = root / "status"
            escaped = root / "escaped"
            worker = f"import time; from pathlib import Path; time.sleep(4); Path({str(escaped)!r}).touch()"
            wrapper = subprocess.Popen([
                sys.executable, "-c",
                "import os,subprocess,sys; p=subprocess.Popen([sys.executable,sys.argv[1], '--wrapper-pid',str(os.getpid()),sys.argv[2],'30',sys.executable,'-c',sys.argv[3]]); p.wait()",
                str(BASE / "supervise-build.py"), str(status), worker])
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    try:
                        receipt = json.loads(status.read_text())
                        if receipt["state"] == "running":
                            break
                    except (FileNotFoundError, ValueError):
                        pass
                    time.sleep(.05)
                else:
                    self.fail("running receipt missing")
                for role in ("supervisor", "guardian"):
                    identity = receipt[role]
                    self.assertGreater(identity["start_ticks"], 0)
                    self.assertEqual(identity["boot_id"], Path("/proc/sys/kernel/random/boot_id").read_text().strip())
                wrapper.kill()
                wrapper.wait(timeout=3)
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    receipt = json.loads(status.read_text())
                    if receipt["state"] == "finished":
                        break
                    time.sleep(.05)
                self.assertEqual(receipt, {"state": "finished", "exit_code": 143, "reason": "interrupted"})
                time.sleep(4)
                self.assertFalse(escaped.exists())
            finally:
                if wrapper.poll() is None:
                    wrapper.kill()
                    wrapper.wait(timeout=3)

    def test_supervisor_exit_and_timeout(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name, limit, code, expected in (
                ("failure", 5, "raise SystemExit(42)", 42),
                ("success", 5, "pass", 0),
                ("timeout", 1, "import time; time.sleep(30)", 124),
            ):
                status = root / name
                result = subprocess.run([sys.executable, str(BASE / "supervise-build.py"), str(status), str(limit), sys.executable, "-c", code], timeout=10)
                self.assertEqual(result.returncode, expected)
                self.assertEqual(json.loads(status.read_text())["exit_code"], expected)

    def test_timeout_stops_descendant(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            marker = root / "escaped"
            child = f"import time; from pathlib import Path; time.sleep(3); Path({str(marker)!r}).touch()"
            parent = f"import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',{child!r}]); time.sleep(30)"
            result = subprocess.run([sys.executable, str(BASE / "supervise-build.py"), str(root / "status"), "1", sys.executable, "-c", parent], timeout=10)
            self.assertEqual(result.returncode, 124)
            import time
            time.sleep(2)
            self.assertFalse(marker.exists())

    def test_interrupted_build_cannot_publish(self):
        import time
        import signal
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            status = root / "status"
            marker = root / "build-complete"
            code = f"import time; from pathlib import Path; time.sleep(4); Path({str(marker)!r}).touch()"
            proc = subprocess.Popen([sys.executable, str(BASE / "supervise-build.py"), str(status), "30", sys.executable, "-c", code])
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if status.exists() and status.stat().st_size and json.loads(status.read_text())["state"] == "running":
                        break
                    time.sleep(0.05)
                else:
                    self.fail("supervisor did not start")
                proc.send_signal(signal.SIGTERM)
                self.assertEqual(proc.wait(timeout=8), 143)
                self.assertEqual(json.loads(status.read_text()), {"state": "finished", "exit_code": 143, "reason": "interrupted"})
                time.sleep(4)
                self.assertFalse(marker.exists())
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=8)

    def test_sigkill_supervisor_stops_worker_and_descendant(self):
        import time
        import signal
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ready, marker = root / "ready", root / "escaped"
            child = f"import time; from pathlib import Path; Path({str(ready)!r}).touch(); time.sleep(3); Path({str(marker)!r}).touch()"
            worker = f"import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',{child!r}]); time.sleep(15)"
            proc = subprocess.Popen([sys.executable, str(BASE / "supervise-build.py"), str(root / "status"), "20", sys.executable, "-c", worker])
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(ready.exists())
                proc.kill()
                self.assertEqual(proc.wait(timeout=3), -signal.SIGKILL)
                time.sleep(3.5)
                self.assertFalse(marker.exists())
                self.assertNotEqual(json.loads((root / "status").read_text())["state"], "finished")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)

    def test_cleanup_timeout_cannot_report_success(self):
        import importlib.util
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("supervisor", BASE / "supervise-build.py")
        supervisor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(supervisor)
        original = subprocess.Popen.wait

        def injected_wait(proc, timeout=None):
            if timeout == 10:
                original(proc, timeout=5)
                raise subprocess.TimeoutExpired(proc.args, timeout)
            return original(proc, timeout=timeout)

        with tempfile.TemporaryDirectory() as d:
            status = Path(d) / "status"
            with patch.object(subprocess.Popen, "wait", injected_wait):
                rc = supervisor.run(status, 5, [sys.executable, "-c", "pass"])
            self.assertEqual(rc, 125)
            self.assertEqual(json.loads(status.read_text()),
                             {"state": "cleanup_failed", "exit_code": 125, "reason": "cleanup_timeout"})

    def test_cleanup_os_error_cannot_report_success(self):
        import importlib.util
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("supervisor", BASE / "supervise-build.py")
        supervisor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(supervisor)
        original = subprocess.Popen.wait

        def injected_wait(proc, timeout=None):
            if timeout == 10:
                original(proc, timeout=5)
                raise OSError("injected cleanup failure")
            return original(proc, timeout=timeout)

        with tempfile.TemporaryDirectory() as d:
            status = Path(d) / "status"
            with patch.object(subprocess.Popen, "wait", injected_wait):
                rc = supervisor.run(status, 5, [sys.executable, "-c", "pass"])
            self.assertEqual(rc, 125)
            self.assertEqual(json.loads(status.read_text()),
                             {"state": "cleanup_failed", "exit_code": 125, "reason": "cleanup_error"})

    def test_publication_single_link_and_no_replace(self):
        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            pending = stage / "build-complete.pending"
            published = stage / "build-complete"
            pending.write_text("verified")
            pending.chmod(0o600)
            inode = pending.stat().st_ino
            published.write_text("existing")
            command = [sys.executable, str(BASE / "publish-build.py"), d]
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(published.read_text(), "existing")
            published.unlink()
            subprocess.run(command, check=True)
            self.assertFalse(pending.exists())
            self.assertEqual(published.stat().st_nlink, 1)
            self.assertEqual(published.stat().st_ino, inode)
            self.assertEqual(published.stat().st_mode & 0o777, 0o600)

    def test_publication_fifo_refused(self):
        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            os.mkfifo(stage / "build-complete.pending")
            result = subprocess.run([sys.executable, str(BASE / "publish-build.py"), d],
                                    capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"invalid marker", result.stderr)
            self.assertFalse((stage / "build-complete").exists())

    def test_publication_inode_substitution_refused(self):
        import importlib.util
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("publisher", BASE / "publish-build.py")
        publisher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(publisher)
        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            pending = stage / "build-complete.pending"
            pending.write_text("verified")
            pending.chmod(0o600)
            original = publisher.rename_noreplace
            def substituted(*args, **kwargs):
                if args[1] == "build-complete.pending":
                    pending.rename(stage / "original")
                    pending.write_text("substituted")
                return original(*args, **kwargs)
            with patch.object(publisher, "rename_noreplace", substituted):
                with self.assertRaisesRegex(ValueError, "publication inode changed"):
                    publisher.publish(stage)
            self.assertFalse((stage / "build-complete").exists())

    def test_publication_fsync_failure_rolls_back(self):
        import importlib.util
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("publisher", BASE / "publish-build.py")
        publisher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(publisher)
        for failure in (1, 2):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as d:
                stage = Path(d)
                (stage / "build-complete.pending").write_text("verified")
                (stage / "build-complete.pending").chmod(0o600)
                original = os.fsync
                calls = []
                def injected(fd):
                    calls.append(fd)
                    if len(calls) == failure:
                        raise OSError("injected fsync failure")
                    original(fd)
                with patch.object(os, "fsync", injected):
                    with self.assertRaisesRegex(OSError, "injected fsync failure"):
                        publisher.publish(stage)
                self.assertFalse((stage / "build-complete").exists())
                self.assertEqual((stage / "build-complete.pending").read_text(), "verified")

    def test_wheel_inventory_and_content(self):
        import base64, csv, hashlib, io, stat
        from zipfile import ZipInfo
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            prefix = "cptr/frontend/build/"
            assets = root / prefix
            assets.mkdir(parents=True)
            (assets / "index.html").write_bytes(b"index")
            (assets / "worker.js").write_bytes(b"worker")
            (root / "cptr/module.py").write_bytes(b"value=1")
            dist = "fixture-1.0.dist-info/"
            record = dist + "RECORD"
            variants = ("valid", "missing", "changed", "extra", "corrupt", "traversal",
                        "symlink", "unrecorded", "wrong_size", "bad_hash",
                        "duplicate_record", "backend_changed")
            for variant in variants:
                with self.subTest(variant=variant):
                    wheel = root / "fixture.whl"
                    files = {prefix+"index.html":b"index", "cptr/module.py":b"value=1",
                             dist+"WHEEL":b"Wheel-Version: 1.0",dist+"METADATA":b"Metadata-Version: 2.1"}
                    if variant != "missing":
                        files[prefix+"worker.js"] = b"wrong" if variant=="changed" else b"worker"
                    if variant == "extra":files[prefix+"extra.js"]=b"extra"
                    if variant == "traversal":files["../escape"]=b"bad"
                    if variant == "symlink":files["cptr/link"]=b"module.py"
                    if variant == "backend_changed":files["cptr/module.py"]=b"value=2"
                    out=io.StringIO(newline="")
                    rows=csv.writer(out)
                    for name,data in files.items():
                        if variant=="unrecorded" and name.endswith("worker.js"):continue
                        hash_value=base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
                        if variant=="bad_hash" and name.endswith("worker.js"):hash_value="bad"
                        row=(name,"sha256="+hash_value,len(data)+(1 if variant=="wrong_size" and name.endswith("worker.js") else 0))
                        rows.writerow(row)
                        if variant=="duplicate_record" and name.endswith("worker.js"):rows.writerow(row)
                    rows.writerow((record,"",""))
                    with ZipFile(wheel,"w") as z:
                        for name,data in files.items():
                            if variant=="symlink" and name=="cptr/link":
                                info=ZipInfo(name);info.create_system=3;info.external_attr=(stat.S_IFLNK|0o777)<<16
                                z.writestr(info,data)
                            else:z.writestr(name,data)
                        z.writestr(record,out.getvalue())
                    if variant=="corrupt":wheel.write_bytes(b"invalid archive")
                    result=subprocess.run([sys.executable,str(BASE/"verify-wheel.py"),str(root),str(root)],capture_output=True,timeout=5)
                    self.assertEqual(result.returncode==0,variant=="valid",result.stderr)


if __name__ == "__main__":
    unittest.main()