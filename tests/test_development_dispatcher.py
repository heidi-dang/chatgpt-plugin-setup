"""Public development dispatcher: fail-closed, journal and stage regression fixtures."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("dev_dispatch", ROOT / "oneclick/development-dispatcher.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
NODE, NODE_SHA, UV_SHA = "22.1.0", "a" * 64, "b" * 64
RELEASE = "/opt/cptr/releases/fixture"
ARGS = ("fresh", RELEASE, NODE, NODE_SHA, UV_SHA)


class DispatcherTests(unittest.TestCase):
    def test_exact_cli_arguments_and_refusals(self):
        self.assertEqual(module.validate_args(ARGS), ARGS)
        for args in (ARGS[:-1], ("bad", *ARGS[1:]), ("fresh", "/tmp/test", *ARGS[2:]),
                     ("fresh", *ARGS[1:2], "21.0.0", *ARGS[3:]),
                     ("fresh", *ARGS[1:3], "bad", ARGS[4])):
            with self.subTest(args=args), self.assertRaises(module.DispatchError):
                module.validate_args(args)

    def test_supported_ubuntu_does_not_require_disposable_acknowledgement(self):
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(module.Path, "read_text", return_value='ID=ubuntu\nVERSION_ID="24.04"\n'):
            module.require_compatible_host()
        with patch.object(module.Path, "read_text", return_value='ID=debian\nVERSION_ID="12"\n'):
            with self.assertRaises(module.DispatchError) as error:
                module.require_compatible_host()
        self.assertEqual(error.exception.code, 65)

    def test_unprivileged_call_refuses_before_host_changes(self):
        if os.geteuid() == 0:
            self.skipTest("root runner cannot test non-root refusal")
        with patch.object(module, "checked") as checked:
            with self.assertRaises(module.DispatchError) as error:
                module.main(ARGS)
        self.assertEqual(error.exception.code, 77)
        checked.assert_not_called()

    def test_phase_absent_partial_and_untrusted(self):
        with tempfile.TemporaryDirectory() as temp:
            release = Path(temp) / "release"
            self.assertEqual(module.phase(str(release)), "absent")
            release.mkdir()
            self.assertEqual(module.phase(str(release)), "partial")
            status = Path(str(release) + ".status.json")
            status.write_text("{}")
            self.assertEqual(module.phase(str(release)), "built" if os.getuid() else "sealed")
            status.unlink()
            release.rmdir()
            release.symlink_to(temp)
            status.write_text("{}")
            with self.assertRaises(module.DispatchError):
                module.phase(str(release))

    def test_journal_atomic_binding_and_interruption_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "var/lib").mkdir(parents=True)
            (root / "var/lib").chmod(0o755)
            module.save_progress(RELEASE, "bootstrap-intent", NODE, NODE_SHA, UV_SHA, root=root, root_uid=os.getuid())
            journal = root / "var/lib/.cptr-development-pipeline.json"
            self.assertEqual(stat.S_IMODE(journal.stat().st_mode), 0o600)
            self.assertEqual(json.loads(journal.read_text())["stage"], "bootstrap-intent")
            with self.assertRaises(module.DispatchError):
                module.save_progress(RELEASE, "build-intent", NODE, NODE_SHA, UV_SHA, root=root, root_uid=os.getuid())
            module.save_progress(RELEASE, "bootstrap-complete", NODE, NODE_SHA, UV_SHA, root=root, root_uid=os.getuid())
            module.save_progress(RELEASE, "build-intent", NODE, NODE_SHA, UV_SHA, root=root, root_uid=os.getuid())
            with self.assertRaises(module.DispatchError):
                module.save_progress(RELEASE, "bootstrap-intent", NODE, NODE_SHA, UV_SHA, root=root, root_uid=os.getuid())
            self.assertEqual(json.loads(journal.read_text())["stage"], "build-intent")
            with self.assertRaises(module.DispatchError) as error:
                module.save_progress(RELEASE, "install-complete", NODE, "c"*64, UV_SHA, root=root, root_uid=os.getuid())
            self.assertEqual(error.exception.code, 73)
            self.assertEqual(json.loads(journal.read_text())["stage"], "build-intent")
            self.assertEqual(list(journal.parent.glob(".cptr-pipeline-*")), [])

    def test_builder_and_tuple_binding(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "var/lib").mkdir(parents=True)
            (root / "var/lib").chmod(0o755)
            binding = {"uid": 1000, "gid": 1000, "name": "builder", "tuple": "pinned"}
            def record(stage, identity):
                module.save_progress(RELEASE, stage, NODE, NODE_SHA, UV_SHA,
                                     root=root, root_uid=os.getuid(), binding=identity)
            record("bootstrap-intent", binding)
            for key in binding:
                with self.assertRaises(module.DispatchError):
                    record("bootstrap-complete", dict(binding, **{key: "changed"}))
            record("bootstrap-complete", binding)
            for stage in module.STAGES[2:]:
                record(stage, binding)
            with self.assertRaises(module.DispatchError):
                record("install-intent", binding)

    def test_all_interruption_boundaries(self):
        for index, interrupted in enumerate(module.STAGES):
            with self.subTest(stage=interrupted), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                (root / "var/lib").mkdir(parents=True)
                (root / "var/lib").chmod(0o755)
                def record(stage):
                    module.save_progress(RELEASE, stage, NODE, NODE_SHA, UV_SHA,
                                         root=root, root_uid=os.getuid())
                for stage in module.STAGES[:index+1]:
                    record(stage)
                record(interrupted)
                for stage in module.STAGES[index+1:]:
                    record(stage)
                journal = root / "var/lib/.cptr-development-pipeline.json"
                self.assertEqual(json.loads(journal.read_text())["stage"], "install-complete")

    def test_sealed_artifact_binding_cannot_change_or_disappear(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "var/lib").mkdir(parents=True)
            (root / "var/lib").chmod(0o755)
            def record(stage, digest=None):
                module.save_progress(RELEASE, stage, NODE, NODE_SHA, UV_SHA,
                                     root=root, root_uid=os.getuid(), artifact_digest=digest)
            for stage in module.STAGES[:5]:
                record(stage)
            record("seal-complete", "a"*64)
            for digest in (None, "b"*64):
                with self.assertRaises(module.DispatchError):
                    record("install-intent", digest)
            record("install-intent", "a"*64)
            record("install-complete", "a"*64)

    def test_failed_build_preserved_and_running_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            release = Path(temp) / "release"
            release.mkdir()
            (release / "evidence").write_text("preserve")
            status = Path(str(release) + ".status.json")
            status.write_text(json.dumps({"state": "running", "pid": 1}))
            status.chmod(0o600)
            with self.assertRaises(module.DispatchError):
                module.preserve_failed_build(release, os.getuid())
            self.assertTrue(release.exists())
            status.write_text(json.dumps({"state": "finished", "exit_code": 1}))
            archive = module.preserve_failed_build(release, os.getuid())
            self.assertFalse(release.exists())
            self.assertFalse(status.exists())
            self.assertEqual((archive / "release/evidence").read_text(), "preserve")
            self.assertEqual(json.loads((archive / status.name).read_text())["exit_code"], 1)

    def test_archive_subprocess_interruption_after_output_move(self):
        with tempfile.TemporaryDirectory() as temp:
            release = Path(temp) / "release"
            release.mkdir()
            (release / "evidence").write_text("preserve")
            status = Path(str(release) + ".status.json")
            status.write_text(json.dumps({"state": "finished", "exit_code": 1}))
            status.chmod(0o600)
            child = """
import os, runpy, sys
m = runpy.run_path(sys.argv[1])
original = os.rename
def interrupt(*args, **kwargs):
    original(*args, **kwargs)
    os._exit(91)
os.rename = interrupt
m["preserve_failed_build"](sys.argv[2], os.getuid())
"""
            result = subprocess.run([sys.executable, "-c", child,
                str(ROOT / "oneclick/development-dispatcher.py"), str(release)], timeout=15)
            self.assertEqual(result.returncode, 91)
            self.assertFalse(release.exists())
            self.assertTrue(status.exists())
            archive = module.preserve_failed_build(release, os.getuid())
            self.assertFalse(status.exists())
            self.assertTrue((archive / status.name).exists())
            evidence = list(Path(temp).glob(".failed-*/release/evidence"))
            self.assertEqual(len(evidence), 1)
            self.assertEqual(evidence[0].read_text(), "preserve")

    def test_archive_inherited_lock_and_wrong_descriptor(self):
        import fcntl
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)
            releases = parent / "releases"
            releases.mkdir()
            release = releases / "fixture"
            release.mkdir()
            status = releases / "fixture.status.json"
            status.write_text(json.dumps({"state": "finished", "exit_code": 1}))
            status.chmod(0o600)
            wrong = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            fd = os.open(releases, os.O_RDONLY | os.O_DIRECTORY)
            try:
                with self.assertRaises(module.DispatchError):
                    module.preserve_failed_build(release, os.getuid(), archive_parent=parent, parent_fd=wrong)
                self.assertTrue(release.exists())
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                archive = module.preserve_failed_build(release, os.getuid(), archive_parent=parent, parent_fd=fd)
                self.assertTrue((archive / status.name).exists())
                contender = os.open(releases, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(contender)
                self.assertEqual(list(releases.iterdir()), [])
            finally:
                os.close(wrong)
                os.close(fd)

    def test_archive_outside_delegated_release_parent(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)
            releases = parent / "releases"
            releases.mkdir(mode=0o755)
            release = releases / "fixture"
            release.mkdir()
            status = releases / "fixture.status.json"
            status.write_text(json.dumps({"state": "finished", "exit_code": 1}))
            status.chmod(0o600)
            archive = module.preserve_failed_build(release, os.getuid(), archive_parent=parent)
            self.assertEqual(archive.parent, parent)
            self.assertEqual(archive.stat().st_uid, os.geteuid())
            self.assertEqual(stat.S_IMODE(archive.stat().st_mode), 0o700)
            self.assertEqual(list(releases.iterdir()), [])
            release.mkdir()
            status.write_text(json.dumps({"state": "finished", "exit_code": 0}))
            self.assertEqual({p.name for p in releases.iterdir()},
                             {release.name, status.name})
            self.assertTrue((archive / status.name).exists())

    def test_resume_normalizes_only_private_runtime_then_rechecks_strict_scan(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            stage = Path(temp) / "stage"
            stage.mkdir(mode=0o700)
            for name in ("computer", "computer/.venv", "python-runtime"):
                (stage / name).mkdir(mode=0o700)
            writable = stage / "computer/.venv/dependency.py"
            writable.write_text("private content")
            writable.chmod(0o664)
            controller = Mock()
            def scan(path, root):
                if writable.stat().st_mode & 0o022:
                    raise RuntimeError("Writable release resource")
                return [], os.getuid()
            controller.scan_release_for_seal.side_effect = scan
            user = types.SimpleNamespace(pw_name="builder", pw_uid=os.getuid())
            def run(command, *, env, pass_fds=()):
                self.assertEqual(pass_fds, ())
                self.assertNotIn("CPTR_INSTALLER_LOCK_FD", env)
                self.assertEqual(command[:4], ["/usr/sbin/runuser", "-u", "builder", "--"])
                subprocess.run(command[4:], check=True, env=env)
            with patch.object(module, "checked", side_effect=run):
                module.repair_private_runtime_modes(controller, stage, user, {"CPTR_INSTALLER_LOCK_FD":"123"})
                self.assertEqual(writable.stat().st_mode & 0o777, 0o644)
                controller.scan_release_for_seal.side_effect = RuntimeError("Foreign release resource")
                with self.assertRaisesRegex(RuntimeError, "Foreign release"):
                    module.repair_private_runtime_modes(controller, stage, user, {})
            self.assertEqual(writable.read_text(), "private content")

    def test_status_and_verify_do_not_require_host_compatibility_check(self):
        calls = []
        with patch.object(module.os, "geteuid", return_value=0), \
             patch.object(module, "run_stage", side_effect=lambda *a, **k: calls.append(a)), \
             patch.object(module, "pipeline_status", return_value=None), \
             patch.object(module, "require_compatible_host", side_effect=AssertionError("must not run")):
            module.main(("status", *ARGS[1:]))
            module.main(("verify", *ARGS[1:]))
        self.assertEqual([a[1] for a in calls], ["status", "verify"])

    def test_status_reports_unsealed_legacy_build_without_mutation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "var/lib").mkdir(parents=True)
            (root / "var/lib").chmod(0o755)
            uid = os.getuid() or 1000
            release = root / RELEASE.lstrip("/")
            release.mkdir(parents=True)
            journal = root / "var/lib/.cptr-development-pipeline.json"
            binding = {"uid": uid, "gid": uid, "name": "fixture", "tuple": "pinned"}
            for stage in module.STAGES[:3]:
                module.save_progress(RELEASE, stage, NODE, NODE_SHA, UV_SHA,
                                     root=root, root_uid=os.getuid(), binding=binding)
            status = Path(str(release)+".status.json")
            status.write_text(json.dumps({"state":"running","pid":22237}))
            status.chmod(0o600)
            if os.getuid() == 0:
                os.chown(status, uid, uid)
            before = (journal.read_bytes(), status.read_bytes())
            result = module.pipeline_status(RELEASE,NODE,NODE_SHA,UV_SHA,root=root,root_uid=os.getuid())
            self.assertEqual(result["pipeline_stage"],"build-intent")
            self.assertEqual(result["build_receipt"],"termination_unverified")
            self.assertEqual(result["installation"],"not_committed")
            self.assertFalse(result["release_qualified"])
            self.assertEqual((journal.read_bytes(), status.read_bytes()),before)
            with self.assertRaises(module.DispatchError):
                module.pipeline_status(RELEASE,NODE,"c"*64,UV_SHA,root=root,root_uid=os.getuid())

    def test_main_resume_sealed_and_completed(self):
        import contextlib
        from unittest.mock import Mock
        binding = {"uid": 1000, "gid": 1000, "name": "builder", "tuple": "pinned"}
        for stage in ("seal-intent", "seal-complete", "install-complete"):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temp:
                journal = Path(temp) / "journal"
                saved = dict(version=1, release=RELEASE, node=NODE, node_digest=NODE_SHA,
                             uv_digest=UV_SHA, stage=stage, binding=binding,
                             artifact_digest="a"*64)
                journal.write_text(json.dumps(saved))
                journal.chmod(0o600)
                controller = Mock()
                controller._tuple_from_pins.return_value = "pinned"
                controller.validate_sealed_release.return_value = "a"*64
                controller.scan_release_for_seal.return_value = ([], 1000)
                real_path = Path
                def mapped(value):
                    return journal if str(value) == "/var/lib/.cptr-development-pipeline.json" else real_path(value)
                def load(path):
                    if str(path).endswith("global-installer-lock.py"):
                        return {"KEY": "CPTR_INSTALLER_LOCK_FD", "locked": lambda: contextlib.nullcontext(123)}
                    return {"DevelopmentOrchestrator": lambda base: controller}
                with patch.object(module, "Path", side_effect=mapped), \
                     patch.object(module.os, "geteuid", return_value=0), \
                     patch.object(module.stat, "S_ISREG", return_value=True), \
                     patch.object(module.os, "fstat", return_value=types.SimpleNamespace(
                         st_mode=0o100600, st_uid=0, st_nlink=1, st_size=journal.stat().st_size)), \
                     patch.object(module, "require_compatible_host"), \
                     patch.object(module, "build_account", return_value=types.SimpleNamespace(
                         pw_uid=1000, pw_gid=1000, pw_name="builder")), \
                     patch.object(module.runpy, "run_path", side_effect=load), \
                     patch.object(module, "save_progress") as record, \
                     patch.object(module, "run_stage") as run:
                    module.main(("resume", *ARGS[1:]))
                    if stage == "install-complete":
                        run.assert_called_once_with("development", "verify", *ARGS[1:], fd=123)
                        record.assert_not_called()
                    else:
                        self.assertEqual(run.call_args_list[-1].args[0], "development")
                        self.assertIn(run.call_args_list[-1].args[1], ("fresh", "resume"))
                        self.assertEqual(record.call_args.args[1], "install-complete")
                        if stage == "seal-intent":
                            self.assertEqual(run.call_args_list[0].args, ("seal", RELEASE))
                    saved.pop("binding")
                    journal.write_text(json.dumps(saved))
                    run.reset_mock()
                    with self.assertRaises(module.DispatchError) as error:
                        module.main(("resume", *ARGS[1:]))
                    self.assertEqual(error.exception.code, 73)
                    run.assert_not_called()

    def test_main_failed_build_retry(self):
        import contextlib
        import fcntl
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            releases = root / "releases"
            releases.mkdir(mode=0o755)
            release = releases / "fixture"
            release.mkdir()
            (release / "evidence").write_text("failed output")
            status = releases / "fixture.status.json"
            status.write_text(json.dumps({"state": "finished", "exit_code": 1}))
            status.chmod(0o600)
            journal = root / "journal"
            uid, gid = os.getuid(), os.getgid()
            binding = dict(uid=uid, gid=gid, name="builder", tuple="pinned")
            journal.write_text(json.dumps(dict(version=1, release=RELEASE,
                node=NODE, node_digest=NODE_SHA, uv_digest=UV_SHA,
                stage="build-intent", binding=binding)))
            journal.chmod(0o600)
            controller = Mock()
            controller._tuple_from_pins.return_value = "pinned"
            controller.scan_release_for_seal.return_value = ([], uid)
            controller.validate_sealed_release.return_value = "a"*64
            events = []
            def verify(*args):
                if json.loads(status.read_text())["exit_code"]:
                    raise RuntimeError("failed build")
            controller.verify_marker_and_status.side_effect = verify
            def mapped(value):
                if str(value) == RELEASE:
                    return release
                if str(value) == RELEASE + ".status.json":
                    return status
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
            def retry(command, *, pass_fds, env):
                self.assertEqual(len(pass_fds), 1)
                fd = pass_fds[0]
                self.assertIn("CPTR_BUILD_PARENT_FD=" + str(fd), command)
                self.assertIn("PATH=/opt/cptr-toolchain/bin:/usr/local/bin:/usr/bin:/bin", command)
                self.assertNotIn("CPTR_INSTALLER_LOCK_FD", env)
                contender = os.open(releases, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(contender)
                self.assertFalse(release.exists())
                self.assertFalse(status.exists())
                archives = list(root.glob(".failed-*/fixture/evidence"))
                self.assertEqual(len(archives), 1)
                self.assertEqual(archives[0].read_text(), "failed output")
                events.append("retry")
                release.mkdir()
                status.write_text(json.dumps({"state": "finished", "exit_code": 0}))
            real_fstat = os.fstat
            def trusted_journal(fd):
                info = real_fstat(fd)
                if any((info.st_dev, info.st_ino) == (target.stat().st_dev, target.stat().st_ino)
                       for target in (journal, root)):
                    return types.SimpleNamespace(st_mode=info.st_mode, st_uid=0,
                        st_nlink=info.st_nlink, st_size=info.st_size)
                return info
            def record(*args, **kwargs):
                events.append(args[1])
            def stage(*args, **kwargs):
                self.assertEqual(kwargs["fd"], 123)
                events.append(args[0])
            with patch.object(module, "Path", side_effect=mapped), \
                 patch.object(module.os, "geteuid", return_value=0), \
                 patch.object(module.os, "fstat", side_effect=trusted_journal), \
                 patch.object(module, "require_compatible_host"), \
                 patch.object(module, "build_account", return_value=types.SimpleNamespace(
                     pw_uid=uid, pw_gid=gid, pw_name="builder")), \
                 patch.object(module.runpy, "run_path", side_effect=load), \
                 patch.object(module, "save_progress", side_effect=record), \
                 patch.object(module, "checked", side_effect=retry), \
                 patch.object(module, "run_stage", side_effect=stage):
                module.main(("resume", *ARGS[1:]))
            self.assertEqual(events, ["retry", "build-complete", "seal-intent",
                "seal", "seal-complete", "install-intent", "development", "install-complete"])

    def test_new_public_dispatcher_and_legacy_compatibility(self):
        source = (ROOT / "install.sh").read_text()
        self.assertIn('exec /usr/bin/python3 -I "$base/oneclick/development-dispatcher.py"', source)
        self.assertIn('exec /usr/bin/python3 -I "$base/oneclick/installer-resource-adapters.py"', source)
        result = subprocess.run(["/bin/bash", str(ROOT / "install.sh"), "--development",
                                 "fresh", RELEASE, NODE, NODE_SHA, UV_SHA],
                                capture_output=True, text=True, timeout=15)
        if os.geteuid() != 0:
            self.assertEqual(result.returncode, 77)
        else:
            self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
