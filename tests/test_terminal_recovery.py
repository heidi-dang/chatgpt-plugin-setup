"""Real SIGKILL and terminal recovery qualification for the local installer."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import runpy
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
ONECLICK = ROOT / "oneclick"
DISPATCHER_PATH = ONECLICK / "development-dispatcher.py"
PINS = {
    "BACKEND_SHA": "1" * 40,
    "PLUGIN_SHA": "2" * 40,
    "EXTENSION_SHA": "3" * 40,
}
TUPLE = " ".join(PINS.values())


def dispatcher():
    return runpy.run_path(str(DISPATCHER_PATH))


def process_identity(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return {
        "pid": pid,
        "start_ticks": int(fields[19]),
        "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
    }


def wait_for(predicate, timeout=10.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class TerminalRecoveryTests(unittest.TestCase):
    def test_real_sigkill_supervisor_stale_running_recovery(self):
        mod = dispatcher()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            release = root / "release"
            status = root / "release.status.json"
            ready = root / "worker-ready"
            escaped = root / "escaped"
            worker = (
                "import signal, sys, time; from pathlib import Path; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "release=Path(sys.argv[1]); release.mkdir(); "
                "(release/'evidence').write_text('preserve'); "
                "Path(sys.argv[2]).write_text('ready'); time.sleep(1.5); "
                "Path(sys.argv[3]).write_text('escaped')"
            )
            proc = subprocess.Popen([
                sys.executable, str(ONECLICK / "supervise-build.py"),
                str(status), "15", sys.executable, "-c", worker,
                str(release), str(ready), str(escaped),
            ])
            try:
                self.assertTrue(wait_for(lambda: ready.exists() and status.exists()))
                receipt = json.loads(status.read_text())
                self.assertEqual(receipt["state"], "running")
                self.assertEqual(receipt["supervisor"]["pid"], proc.pid)
                self.assertEqual(
                    receipt["supervisor"]["boot_id"],
                    Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                )
                # A live recorded process group is never archived.
                with self.assertRaises(mod["DispatchError"]):
                    mod["preserve_failed_build"](release, os.getuid())
                self.assertTrue(release.is_dir())
                self.assertTrue(status.is_file())
                proc.kill()
                self.assertEqual(proc.wait(timeout=5), -signal.SIGKILL)
                if mod["_identity_alive"](receipt["guardian"]):
                    with self.assertRaises(mod["DispatchError"]):
                        mod["preserve_failed_build"](release, os.getuid())
                archive = None
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    try:
                        archive = mod["preserve_failed_build"](release, os.getuid())
                        break
                    except mod["DispatchError"]:
                        time.sleep(0.05)
                self.assertIsNotNone(archive, "dead supervisor/guardian was not recovered")
                self.assertFalse(release.exists())
                self.assertFalse(status.exists())
                self.assertEqual((archive / "release" / "evidence").read_text(), "preserve")
                preserved = json.loads((archive / "release.status.json").read_text())
                self.assertEqual(preserved["state"], "running")
                self.assertFalse(escaped.exists())
                # Escaped worker could only appear if containment failed.
                time.sleep(1.6)
                self.assertFalse(escaped.exists())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)

    def test_stale_status_temp_is_cleaned_before_next_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            status = root / "release.status.json"
            stale = root / (".release.status.json.tmp-deadbeef")
            stale.write_text('{"state":"running"}\n')
            stale.chmod(0o600)
            result = subprocess.run([
                sys.executable, str(ONECLICK / "supervise-build.py"),
                str(status), "5", sys.executable, "-c", "pass",
            ], timeout=10)
            self.assertEqual(result.returncode, 0)
            self.assertFalse(stale.exists())
            self.assertEqual(json.loads(status.read_text()),
                             {"state": "finished", "exit_code": 0, "reason": "exited"})

    def test_guard_never_spawns_without_supervisor_go(self):
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "spawned"
            control_r, control_w = os.pipe()
            result_r, result_w = os.pipe()
            proc = subprocess.Popen([
                sys.executable, str(ONECLICK / "guard-build-group.py"),
                str(control_r), str(result_w), sys.executable, "-c",
                f"from pathlib import Path; Path({str(marker)!r}).write_text('spawned')",
            ], pass_fds=(control_r, result_w), start_new_session=True)
            os.close(control_r)
            os.close(result_w)
            os.close(control_w)  # EOF without GO: supervisor died before release.
            payload = os.read(result_r, 16)
            self.assertEqual(proc.wait(timeout=5), 125)
            os.close(result_r)
            self.assertEqual(payload, b"125")
            self.assertFalse(marker.exists())

    def test_real_sigkill_partial_archive_reuses_single_archive(self):
        mod = dispatcher()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            release = root / "release"
            release.mkdir()
            (release / "evidence").write_text("preserve")
            status = root / "release.status.json"
            status.write_text(json.dumps({"state": "finished", "exit_code": 1}))
            status.chmod(0o600)
            child = """
import os, runpy, signal, sys
m = runpy.run_path(sys.argv[1])
original = os.rename
def interrupt(*args, **kwargs):
    result = original(*args, **kwargs)
    os.kill(os.getpid(), signal.SIGKILL)
    return result
os.rename = interrupt
m["preserve_failed_build"](sys.argv[2], os.getuid())
"""
            result = subprocess.run(
                [sys.executable, "-c", child, str(DISPATCHER_PATH), str(release)],
                timeout=15,
            )
            self.assertEqual(result.returncode, -signal.SIGKILL)
            self.assertFalse(release.exists())
            self.assertTrue(status.exists())
            first = list(root.glob(".failed-*"))
            self.assertEqual(len(first), 1)
            self.assertTrue((first[0] / "release/evidence").exists())
            archive = mod["preserve_failed_build"](release, os.getuid())
            self.assertEqual(archive, first[0])
            self.assertEqual(len(list(root.glob(".failed-*"))), 1)
            self.assertFalse(status.exists())
            self.assertEqual((archive / "release/evidence").read_text(), "preserve")
            self.assertEqual(json.loads((archive / "release.status.json").read_text())["exit_code"], 1)

    def test_empty_partial_archive_is_reused_after_pre_move_crash(self):
        mod = dispatcher()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            release = root / "release"
            release.mkdir()
            (release / "evidence").write_text("preserve")
            status = root / "release.status.json"
            status.write_text(json.dumps({"state": "finished", "exit_code": 2}))
            status.chmod(0o600)
            empty = root / (".failed-release-" + "a" * 32)
            empty.mkdir(mode=0o700)
            archive = mod["preserve_failed_build"](release, os.getuid())
            self.assertEqual(archive, empty)
            self.assertEqual(len(list(root.glob(".failed-*"))), 1)
            self.assertTrue((archive / "release/evidence").exists())
            self.assertTrue((archive / "release.status.json").exists())

    def test_real_sigkill_after_supervisor_success_finishes_pending_marker(self):
        mod = dispatcher()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            release = root / "release"
            status = root / "release.status.json"
            ready = root / "wrapper-ready"
            pending_worker = (
                "import os, sys; from pathlib import Path; "
                "release=Path(sys.argv[1]); release.mkdir(mode=0o700); "
                "fd=os.open(release/'build-complete.pending', os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW, 0o600); "
                "os.write(fd, (sys.argv[2]+'\\n').encode()); os.fsync(fd); os.close(fd)"
            )
            wrapper = (
                "import subprocess, sys, time; from pathlib import Path; "
                "subprocess.run([sys.executable, sys.argv[1], sys.argv[2], '15', "
                "sys.executable, '-c', sys.argv[5], sys.argv[3], sys.argv[4]], check=False); "
                "Path(sys.argv[6]).write_text('ready'); time.sleep(30)"
            )
            proc = subprocess.Popen([
                sys.executable, "-c", wrapper,
                str(ONECLICK / "supervise-build.py"), str(status),
                str(release), TUPLE, pending_worker, str(ready),
            ])
            try:
                self.assertTrue(wait_for(lambda: ready.exists(), timeout=10))
                receipt = json.loads(status.read_text())
                self.assertEqual(receipt, {"state": "finished", "exit_code": 0, "reason": "exited"})
                self.assertFalse((release / "build-complete").exists())
                self.assertTrue((release / "build-complete.pending").exists())
                proc.kill()
                self.assertEqual(proc.wait(timeout=5), -signal.SIGKILL)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
            calls = []
            def runner(command):
                calls.append(list(command))
                self.assertEqual(command[0], "/usr/sbin/runuser")
                self.assertEqual(command[-1], str(release))
                subprocess.run(
                    [sys.executable, "-I", str(ONECLICK / "publish-build.py"), str(release)],
                    check=True, timeout=10,
                )
            account = pwd.getpwuid(os.getuid())
            self.assertTrue(mod["complete_pending_marker"](
                release, os.getuid(), PINS, account.pw_name,
                runner=runner, base=ONECLICK,
            ))
            self.assertEqual(len(calls), 1)
            self.assertEqual((release / "build-complete").read_text(), TUPLE + "\n")
            self.assertFalse((release / "build-complete.pending").exists())
            self.assertEqual(json.loads(status.read_text())["exit_code"], 0)

    def test_terminal_receipt_states_and_legacy_fail_closed(self):
        mod = dispatcher()
        now_boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        cases = [
            ("cleanup_failed", {"state": "cleanup_failed", "exit_code": 125,
                                "reason": "cleanup_timeout"}, True),
            ("legacy-running", {"state": "running", "pid": 999999}, False),
            ("legacy-starting", {"state": "starting"}, False),
            ("dead-running", {
                "state": "running", "pid": 999999,
                "supervisor": {"pid": 999999, "start_ticks": 1, "boot_id": now_boot},
                "guardian": {"pid": 999998, "start_ticks": 1, "boot_id": now_boot},
            }, True),
            ("dead-starting", {
                "state": "starting",
                "supervisor": {"pid": 999999, "start_ticks": 1, "boot_id": now_boot},
            }, True),
            ("live-starting", {
                "state": "starting", "supervisor": process_identity(os.getpid()),
            }, False),
        ]
        for name, receipt, allowed in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                release = root / "release"
                release.mkdir()
                (release / "evidence").write_text("preserve")
                status = root / "release.status.json"
                status.write_text(json.dumps(receipt))
                status.chmod(0o600)
                if allowed:
                    archive = mod["preserve_failed_build"](release, os.getuid())
                    self.assertTrue((archive / "release/evidence").exists())
                    self.assertEqual(
                        json.loads((archive / "release.status.json").read_text()), receipt
                    )
                else:
                    with self.assertRaises(mod["DispatchError"]):
                        mod["preserve_failed_build"](release, os.getuid())
                    self.assertTrue(release.is_dir())
                    self.assertTrue(status.is_file())

    def test_main_resumes_pending_marker_without_duplicate_build(self):
        import contextlib
        import types
        from unittest.mock import Mock, patch
        spec = importlib.util.spec_from_file_location(
            "terminal_dispatcher_main", DISPATCHER_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        RELEASE = "/opt/cptr/releases/fixture"
        NODE, NODE_SHA, UV_SHA = "22.1.0", "a" * 64, "b" * 64
        ARGS = ("fresh", RELEASE, NODE, NODE_SHA, UV_SHA)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            releases = root / "releases"
            releases.mkdir(mode=0o755)
            release = releases / "fixture"
            release.mkdir(mode=0o700)
            pending = release / "build-complete.pending"
            pending.write_text(TUPLE + "\n")
            pending.chmod(0o600)
            status = releases / "fixture.status.json"
            status.write_text(json.dumps(
                {"state": "finished", "exit_code": 0, "reason": "exited"}))
            status.chmod(0o600)
            journal = root / "journal"
            journal.write_text(json.dumps(dict(
                version=1, release=RELEASE, node=NODE, node_digest=NODE_SHA,
                uv_digest=UV_SHA, stage="build-intent",
                binding=dict(uid=os.getuid(), gid=os.getgid(),
                             name=pwd.getpwuid(os.getuid()).pw_name,
                             tuple=TUPLE))))
            journal.chmod(0o600)
            events = []
            controller = Mock()
            controller._tuple_from_pins.return_value = TUPLE
            controller.read_manifest.return_value = PINS
            controller.scan_release_for_seal.return_value = ([], os.getuid())
            controller.validate_sealed_release.return_value = "a" * 64
            def verify_marker(*args):
                if not (release / "build-complete").is_file():
                    raise RuntimeError("Release build is not complete")
            controller.verify_marker_and_status.side_effect = verify_marker
            def mapped(value):
                if str(value) == RELEASE:
                    return release
                if str(value) == "/var/lib/.cptr-development-pipeline.json":
                    return journal
                if str(value) == "/var/lib/cptr-oneclick/installer.json":
                    return root / "installer.json"
                return Path(value)
            def load(path):
                if str(path).endswith("global-installer-lock.py"):
                    return {"KEY": "CPTR_INSTALLER_LOCK_FD",
                            "locked": lambda: contextlib.nullcontext(123)}
                return {"DevelopmentOrchestrator": lambda base: controller}
            def checked(command, *, pass_fds=(), env=None):
                if "publish-build.py" in " ".join(command):
                    self.assertIn("/usr/sbin/runuser", command)
                    events.append("publish")
                    subprocess.run(
                        [sys.executable, "-I",
                         str(ONECLICK / "publish-build.py"), str(release)],
                        check=True, timeout=10,
                    )
                    return
                raise AssertionError(f"unexpected stage command: {command}")
            real_fstat = os.fstat
            def trusted_fstat(fd):
                info = real_fstat(fd)
                if any((info.st_dev, info.st_ino) ==
                       (target.stat().st_dev, target.stat().st_ino)
                       for target in (journal, root)):
                    return types.SimpleNamespace(
                        st_mode=info.st_mode, st_uid=0,
                        st_nlink=info.st_nlink, st_size=info.st_size)
                return info
            def record(*args, **kwargs):
                events.append(args[1])
            def stage(*args, **kwargs):
                self.assertEqual(kwargs["fd"], 123)
                events.append(args[0] if args[0] == "seal" else args[1])
            with patch.object(module, "Path", side_effect=mapped), \
                 patch.object(module.os, "geteuid", return_value=0), \
                 patch.object(module.os, "fstat", side_effect=trusted_fstat), \
                 patch.object(module, "require_compatible_host"), \
                 patch.object(module, "build_account", return_value=types.SimpleNamespace(
                     pw_uid=os.getuid(), pw_gid=os.getgid(),
                     pw_name=pwd.getpwuid(os.getuid()).pw_name)), \
                 patch.object(module.runpy, "run_path", side_effect=load), \
                 patch.object(module, "save_progress", side_effect=record), \
                 patch.object(module, "checked", side_effect=checked), \
                 patch.object(module, "run_stage", side_effect=stage):
                module.main(("resume", *ARGS[1:]))
            self.assertEqual(events[:3], ["publish", "build-complete", "seal-intent"])
            self.assertEqual(events[-1], "install-complete")
            self.assertTrue((release / "build-complete").is_file())
            self.assertFalse(pending.exists())

    def test_stale_token_staging_cleanup_is_fail_closed(self):
        spec = importlib.util.spec_from_file_location(
            "terminal_token_cleanup", ONECLICK / "cleanup-token-staging.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "state"
            state.mkdir(mode=0o700)
            empty = state / "token.empty"
            empty.mkdir(mode=0o700)
            full = state / "token.full"
            full.mkdir(mode=0o700)
            (full / "token").write_text("CPTR_API_TOKEN=" + "A" * 64 + "\n")
            (full / "token").chmod(0o600)
            unrelated = state / "other"
            unrelated.mkdir(mode=0o700)
            module.cleanup(state, os.getuid())
            self.assertFalse(empty.exists())
            self.assertFalse(full.exists())
            self.assertTrue(unrelated.is_dir())
            bad = state / "token.bad"
            bad.mkdir(mode=0o755)
            bad.chmod(0o755)
            with self.assertRaises(ValueError):
                module.cleanup(state, os.getuid())
            self.assertTrue(bad.exists())
            bad.chmod(0o700)
            (bad / "token").symlink_to(unrelated)
            with self.assertRaises(ValueError):
                module.cleanup(state, os.getuid())
            self.assertTrue(bad.exists())
            self.assertTrue((bad / "token").is_symlink())

    @unittest.skipIf(os.geteuid() == 0, "prepare fixture uses non-root offline mode")
    def test_real_sigkill_during_prepare_preserves_release_binding(self):
        spec = importlib.util.spec_from_file_location(
            "terminal_adapters", ONECLICK / "installer-resource-adapters.py")
        adapters = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapters)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            release = root / "release"
            (release / "computer/.venv/bin").mkdir(parents=True)
            (release / "plugin/dist/server").mkdir(parents=True)
            cptr = release / "computer/.venv/bin/cptr"
            cptr.write_text("#!/bin/sh\nexit 0\n")
            cptr.chmod(0o700)
            (release / "plugin/dist/server/index.js").write_text("// fixture\n")
            (release / "plugin/dist/server/index.js").chmod(0o600)
            (release / "build-complete").write_text(TUPLE + "\n")
            (release / "build-complete").chmod(0o600)
            for directory, dirs, files in os.walk(release):
                os.chmod(directory, 0o755)
                for name in files:
                    path = Path(directory) / name
                    if not stat.S_IMODE(path.stat().st_mode) & 0o111:
                        path.chmod(0o600)
            token = root / "token"
            token.write_text("CPTR_API_TOKEN=" + "A" * 64 + "\n")
            token.chmod(0o600)
            node = root / "node22"
            node.write_text("#!/bin/sh\nprintf '22\\n'\n")
            node.chmod(0o700)
            wrapper_dir = root / "bin"
            wrapper_dir.mkdir()
            ready = root / "prepare-ready"
            wrapper = wrapper_dir / "python3"
            wrapper.write_text(
                "#!/usr/bin/python3\n"
                "import os, sys, time\n"
                "if any(a.endswith('node_runtime.py') for a in sys.argv[1:]):\n"
                "    ready = os.environ.get('CPTR_TEST_KILL_READY')\n"
                "    if ready:\n"
                "        with open(ready, 'w') as stream:\n"
                "            stream.write('ready'); stream.flush(); os.fsync(stream.fileno())\n"
                "        time.sleep(60)\n"
                "os.execv('/usr/bin/python3', ['/usr/bin/python3', *sys.argv[1:]])\n"
            )
            wrapper.chmod(0o700)
            before = adapters.artifact_digest(release, os.getuid())
            env = dict(os.environ)
            env.update({
                "PATH": str(wrapper_dir) + ":" + env.get("PATH", ""),
                "GITHUB_ACTIONS": "true",
                "CPTR_ONECLICK_CI": "true",
                "CPTR_NODE_RUNTIME": str(node),
                "CPTR_TEST_KILL_READY": str(ready),
            })
            proc = subprocess.Popen([
                "/bin/bash", str(ONECLICK / "prepare.sh"), str(release),
                str(token), str(release / "bundle"), "--offline-test",
            ], env=env, start_new_session=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(wait_for(lambda: ready.exists(), timeout=10))
                # The staging directory must not be inside the sealed release.
                self.assertEqual(
                    [p for p in release.rglob("*") if p.is_dir() and p.name.startswith(".prepare.")],
                    [],
                )
                os.killpg(proc.pid, signal.SIGKILL)
                self.assertTrue(wait_for(lambda: proc.poll() is not None, timeout=5))
                self.assertEqual(proc.wait(timeout=5), -signal.SIGKILL)
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=5)
            # SIGKILL of the whole group is asynchronous for orphaned children;
            # wait until the prepare lock is actually released (a concurrent
            # installer must also fail with 75 while it is still held).
            import fcntl
            lock_path = release / ".prepare.lock"
            def lock_free():
                fd = os.open(lock_path, os.O_RDWR)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return True
                except BlockingIOError:
                    return False
                finally:
                    os.close(fd)
            self.assertTrue(wait_for(lock_free, timeout=5))
            self.assertEqual(adapters.artifact_digest(release, os.getuid()), before)
            env.pop("CPTR_TEST_KILL_READY", None)
            result = subprocess.run([
                "/bin/bash", str(ONECLICK / "prepare.sh"), str(release),
                str(token), str(release / "bundle"), "--offline-test",
            ], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(adapters.artifact_digest(release, os.getuid()), before)
            self.assertEqual(stat.S_IMODE((release / ".prepare.lock").stat().st_mode), 0o600)
            self.assertTrue((release / "bundle/integrity.json").is_file())

    @unittest.skipIf(os.geteuid() != 0, "delegated ownership fixture requires root")
    def test_real_sigkill_before_parent_restore_seal_recovery(self):
        spec = importlib.util.spec_from_file_location(
            "terminal_orchestrator", ONECLICK / "development-orchestrator.py")
        orchestrator_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(orchestrator_module)
        accounts = [
            account for account in pwd.getpwall()
            if account.pw_uid >= 1000 and account.pw_name not in ("root", "cptr", "nobody")
        ]
        if not accounts:
            self.skipTest("No unprivileged build account available")
        builder = accounts[0]
        with tempfile.TemporaryDirectory() as temp:
            host = Path(temp) / "host"
            for relative, mode in (
                ("opt", 0o755), ("opt/cptr", 0o755), ("opt/cptr/releases", 0o755),
                ("var", 0o755), ("var/lib", 0o755), ("var/lib/cptr-oneclick", 0o700),
            ):
                path = host / relative
                path.mkdir(parents=True, exist_ok=True)
                path.chmod(mode)
            base = host / "base"
            base.mkdir(mode=0o700)
            for name in ("global-installer-lock.py", "installer-coordinator.py",
                         "installer-resource-adapters.py"):
                shutil.copyfile(ONECLICK / name, base / name)
                (base / name).chmod(0o600)
            (base / "releases.env").write_text(
                "\n".join(f"{key}={value}" for key, value in PINS.items())
                + "\nRELEASE_QUALIFIED=false\n"
            )
            (base / "releases.env").chmod(0o600)
            release = host / "opt/cptr/releases/local-fixture"
            release.mkdir(mode=0o700)
            for relative in ("computer", "computer/.venv", "computer/.venv/bin",
                             "plugin", "plugin/dist", "plugin/dist/server"):
                (release / relative).mkdir(mode=0o700)
                (release / relative).chmod(0o700)
            for relative, content, mode in (
                ("computer/.venv/bin/python", "#!/bin/sh\nexit 0\n", 0o700),
                ("computer/.venv/bin/cptr", "#!/bin/sh\nexit 0\n", 0o700),
                ("plugin/dist/server/index.js", "// fixture\n", 0o600),
                ("build-complete", TUPLE + "\n", 0o600),
            ):
                path = release / relative
                path.write_text(content)
                path.chmod(mode)
            status = release.with_name(release.name + ".status.json")
            status.write_text(json.dumps({"state": "finished", "exit_code": 0,
                                          "reason": "exited"}) + "\n")
            status.chmod(0o600)
            for root, dirs, files in os.walk(release):
                os.chown(root, builder.pw_uid, builder.pw_gid)
                for name in files:
                    os.chown(os.path.join(root, name), builder.pw_uid, builder.pw_gid)
            os.chown(status, builder.pw_uid, builder.pw_gid)
            os.chown(release.parent, builder.pw_uid, builder.pw_gid)
            child_code = """
import importlib.util, sys
from pathlib import Path
source_dir, base, host, release = sys.argv[1:5]
spec = importlib.util.spec_from_file_location('orch', Path(source_dir) / 'development-orchestrator.py')
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
def fault(point):
    if point == 'before-parent-restore':
        print('ready', flush=True)
        sys.stdin.read()
o = m.DevelopmentOrchestrator(Path(base), Path(host), 0, 0, privileged=True, fault=fault)
o.seal(release, str(Path(base) / 'releases.env'))
"""
            child = subprocess.Popen(
                [sys.executable, "-I", "-c", child_code,
                 str(ONECLICK), str(base), str(host), str(release)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True,
            )
            try:
                self.assertTrue(select.select([child.stdout], [], [], 10)[0])
                line = child.stdout.readline().strip()
                if line != "ready":
                    if child.poll() is None:
                        try:
                            child.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            pass
                    error = child.stderr.read() if child.poll() is not None else ""
                    self.fail(f"seal child did not reach interruption point: {line!r} {error}")
                child.kill()
                self.assertEqual(child.wait(timeout=10), -signal.SIGKILL)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=10)
                if child.stdin is not None:
                    child.stdin.close()
                if child.stdout is not None:
                    child.stdout.close()
                if child.stderr is not None:
                    child.stderr.close()
            self.assertEqual(release.parent.stat().st_uid, builder.pw_uid)
            self.assertEqual(release.stat().st_uid, 0)
            self.assertEqual(status.stat().st_uid, 0)
            controller = orchestrator_module.DevelopmentOrchestrator(
                base, host, 0, 0, privileged=True)
            self.assertEqual(
                controller.seal(str(release), str(base / "releases.env")), "sealed")
            self.assertEqual(release.parent.stat().st_uid, 0)
            self.assertEqual(release.parent.stat().st_gid, 0)
            self.assertEqual(stat.S_IMODE(release.parent.stat().st_mode), 0o755)
            self.assertRegex(controller.validate_sealed_release(release, PINS),
                             r"^[a-f0-9]{64}$")


if __name__ == "__main__":
    unittest.main()
