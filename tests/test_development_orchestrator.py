"""Development orchestration integration tests with isolated fixture roots."""
import importlib.util
import json
import os
from pathlib import Path
import runpy
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
ONECLICK = REPO / "oneclick"
SPEC = importlib.util.spec_from_file_location(
    "development_orchestrator", ONECLICK / "development-orchestrator.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

PINS = {
    "BACKEND_SHA": "1" * 40,
    "PLUGIN_SHA": "2" * 40,
    "EXTENSION_SHA": "3" * 40,
}
TUPLE = " ".join(PINS.values())
NODE = "22.1.0"
NODE_DIGEST = "a" * 64
UV_DIGEST = "b" * 64


class Crash(Exception):
    pass


class FakeSystemd:
    def __init__(self):
        self.states = {u: "inactive" for u in ("cptr-backend.service", "cptr-mcp.service")}
        self.calls = []

    def __call__(self, command):
        self.calls.append(list(command))
        if command[0] != "systemctl":
            raise AssertionError(command)
        if command[1] == "show":
            prop, unit = command[3], command[5]
            if prop == "LoadState":
                return "loaded"
            if prop == "ActiveState":
                return self.states[unit]
            if prop == "User":
                return "cptr"
            if prop == "UnitFileState":
                return "disabled"
            raise AssertionError(prop)
        if command[1] == "start":
            self.states[command[2]] = "active"
            return ""
        if command[1] == "stop":
            self.states[command[2]] = "inactive"
            return ""
        raise AssertionError(command)


class TimingTests(unittest.TestCase):
    def test_timing_preserves_result_and_failure(self):
        import contextlib
        import io
        output = io.StringIO()
        sentinel = object()
        with contextlib.redirect_stderr(output):
            self.assertIs(MODULE.DevelopmentOrchestrator.timed_stage(None, "success", lambda: sentinel), sentinel)
            with self.assertRaisesRegex(ValueError, "original failure"):
                def fail():
                    raise ValueError("original failure")
                MODULE.DevelopmentOrchestrator.timed_stage(None, "failure", fail)
        records = [json.loads(line.split(" ", 1)[1]) for line in output.getvalue().splitlines()]
        self.assertEqual([r["outcome"] for r in records], ["completed", "failed"])
        for record in records:
            self.assertGreaterEqual(record["elapsed_ns"], 0)
            self.assertGreaterEqual(record["block_inputs"], 0)
            self.assertGreaterEqual(record["block_outputs"], 0)


class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.host = Path(tmp.name) / "host"
        for relative, mode in (
            ("opt", 0o755), ("opt/cptr", 0o755), ("opt/cptr/releases", 0o755),
            ("var", 0o755), ("var/lib", 0o755),
            ("var/lib/cptr-oneclick", 0o700), ("var/lib/cptr/data", 0o700),
            ("etc", 0o755), ("etc/cptr", 0o750), ("etc/systemd", 0o755),
            ("etc/systemd/system", 0o755),
        ):
            path = self.host / relative
            path.mkdir(parents=True, exist_ok=True)
            path.chmod(mode)
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.base = self.host / "trusted-base"
        self.base.mkdir(mode=0o700)
        for filename in (
            "global-installer-lock.py",
            "installer-coordinator.py",
            "installer-resource-adapters.py",
            "local-qualification-transaction.py",
        ):
            shutil.copyfile(ONECLICK / filename, self.base / filename)
            os.chmod(self.base / filename, 0o600)
        (self.base / "releases.env").write_text(
            "\n".join(f"{key}={value}" for key, value in PINS.items())
            + "\nRELEASE_QUALIFIED=false\n"
        )
        os.chmod(self.base / "releases.env", 0o600)
        os.chmod(self.base, 0o700)
        self.state_dir = self.host / "var/lib/cptr-oneclick"

    def orchestrator(self, **kwargs):
        kwargs.setdefault("privileged", True)
        return MODULE.DevelopmentOrchestrator(
            self.base, self.host, self.uid, self.gid, **kwargs
        )

    def release_path(self, name="release"):
        return self.host / "opt/cptr/releases" / name

    def create_release(self, name="release", marker=True, status=True,
                       marker_tuple=TUPLE, artifacts=True, status_doc=None):
        release = self.release_path(name)
        release.mkdir(mode=0o700)
        directories = [
            release / "computer",
            release / "computer/.venv",
            release / "computer/.venv/bin",
            release / "plugin",
            release / "plugin/dist",
            release / "plugin/dist/server",
        ]
        for directory in directories:
            directory.mkdir(mode=0o700)
            directory.chmod(0o700)
        release.chmod(0o700)
        if artifacts:
            for relative, content, mode in (
                ("computer/.venv/bin/python", "#!/bin/sh\nexit 0\n", 0o700),
                ("computer/.venv/bin/cptr", "#!/bin/sh\nexit 0\n", 0o700),
                ("plugin/dist/server/index.js", "// fixture\n", 0o600),
            ):
                path = release / relative
                path.write_text(content)
                path.chmod(mode)
        if marker:
            path = release / "build-complete"
            path.write_text(marker_tuple + "\n")
            path.chmod(0o600)
        if status:
            path = release.with_name(release.name + ".status.json")
            receipt = status_doc if status_doc is not None else {
                "state": "finished", "exit_code": 0, "reason": "exited"
            }
            path.write_text(json.dumps(receipt) + "\n")
            path.chmod(0o600)
        return release
    def write_manifest(self, **overrides):
        values = dict(PINS)
        values.update(overrides)
        path = self.host / f"manifest-{len(list(self.host.glob('manifest-*')))}"
        lines = [f"{key}={value}" for key, value in values.items()]
        lines.append("RELEASE_QUALIFIED=false")
        path.write_text("\n".join(lines) + "\n")
        path.chmod(0o600)
        return path

    def test_failed_archive_retry_real_sealer(self):
        dispatcher = runpy.run_path(str(ONECLICK / "development-dispatcher.py"))
        release = self.create_release(status_doc={"state": "finished", "exit_code": 1})
        archive = dispatcher["preserve_failed_build"](
            release, self.uid, archive_parent=release.parent.parent)
        self.assertTrue((archive / release.name / "build-complete").exists())
        release = self.create_release()
        controller = self.orchestrator()
        controller.seal(str(release))
        digest = controller.validate_sealed_release(release, PINS)
        self.assertRegex(digest, r"^[a-f0-9]{64}$")
        self.assertTrue((archive / (release.name + ".status.json")).exists())

    def test_inherited_build_descriptor_wrong_directory(self):
        controller = self.orchestrator(privileged=False)
        release = self.release_path("descriptor-rejection")
        fd = os.open(self.host, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with patch.dict(os.environ, {"CPTR_BUILD_PARENT_FD": str(fd)}), \
                 patch.object(controller, "require_unprivileged_build"), \
                 patch.object(controller, "run_build") as runner:
                with self.assertRaisesRegex(MODULE.OrchestrationError,
                                            "Invalid build-parent descriptor"):
                    controller.build(str(release), self.base / "releases.env")
                runner.assert_not_called()
            self.assertFalse(release.exists())
            self.assertFalse(release.with_name(release.name + ".status.json").exists())
        finally:
            # build owns and closes the inherited descriptor.
            try:
                os.close(fd)
            except OSError:
                pass

    def sealed_release(self, name="release"):
        release = self.create_release(name)
        self.orchestrator().seal(str(release))
        return release

    def snapshot(self, release):
        paths = [release, *sorted(release.rglob("*"))]
        status = release.with_name(release.name + ".status.json")
        if status.exists() or status.is_symlink():
            paths.append(status)
        result = {}
        for path in paths:
            info = path.lstat()
            content = None
            if stat.S_ISREG(info.st_mode):
                content = path.read_bytes()
            result[str(path.relative_to(self.host))] = (
                stat.S_IMODE(info.st_mode), info.st_uid, content
            )
        return result

    def install_runner(self, work, fault=lambda point: None, calls=None):
        work.mkdir(mode=0o700, exist_ok=True)
        core = runpy.run_path(str(self.base / "installer-coordinator.py"))
        adapter = runpy.run_path(str(self.base / "installer-resource-adapters.py"))

        def runner(mode, release, node, node_digest, uv_digest, fd):
            if calls is not None:
                calls.append((mode, release, node, node_digest, uv_digest, fd))
            manifest = {
                "release": "/opt/cptr/releases/" + Path(release).name,
                "node": node,
                "node_digest": node_digest,
                "uv_digest": uv_digest,
                "release_tuple": TUPLE,
                "artifact_digest": adapter["artifact_digest"](Path(release), self.uid),
            }
            class FileAdapter:
                def __init__(self, path):
                    self.path = path
                def apply(self, _manifest):
                    self.path.write_bytes(b"resource")
                def verify(self, _manifest):
                    if not self.path.exists() or self.path.read_bytes() != b"resource":
                        raise ValueError("missing resource")
            adapters = {name: FileAdapter(work / name) for name in core["STEPS"]}
            return core["Installer"](self.state_dir, manifest, adapters, fault).run(mode)
        return runner

    def qualify_orchestrator(self, systemd=None, probe=None, **kwargs):
        systemd = systemd or FakeSystemd()
        probe_calls = []
        runner_calls = []

        def default_probe():
            probe_calls.append(1)
            if probe is not None:
                probe()

        def default_runner(mode, release, node, node_digest, uv_digest, fd):
            runner_calls.append(mode)
            return "committed"

        if "install_runner" in kwargs:
            inner = kwargs["install_runner"]

            def tracked_runner(mode, release, node, node_digest, uv_digest, fd):
                runner_calls.append(mode)
                return inner(mode, release, node, node_digest, uv_digest, fd)

            kwargs["install_runner"] = tracked_runner
        else:
            kwargs["install_runner"] = default_runner
        orchestrator = self.orchestrator(
            systemctl_runner=systemd,
            probe=default_probe,
            verify_installed=lambda release: None,
            verify_config=lambda: None,
            **kwargs,
        )
        orchestrator.runner_calls = runner_calls
        return orchestrator, systemd, probe_calls

    def test_seal_built_release_idempotent_and_preserves_excluded_controls(self):
        release = self.create_release()
        self.assertEqual(stat.S_IMODE((release / "computer/.venv/bin/cptr").stat().st_mode), 0o700)
        self.assertEqual(self.orchestrator().seal(str(release)), "sealed")
        self.assertEqual(self.orchestrator().seal(str(release)), "sealed")
        for relative, expected in (
            ("", 0o755),
            ("computer/.venv/bin/cptr", 0o755),
            ("computer/.venv/bin/python", 0o755),
            ("plugin/dist/server/index.js", 0o644),
            ("build-complete", 0o644),
        ):
            path = release / relative if relative else release
            info = path.lstat()
            self.assertEqual(stat.S_IMODE(info.st_mode), expected, relative)
            self.assertEqual(info.st_uid, self.uid)
        status = release.with_name(release.name + ".status.json")
        self.assertEqual(status.stat().st_uid, self.uid)
        self.assertEqual(stat.S_IMODE(status.stat().st_mode), 0o644)
        digest = self.orchestrator().validate_sealed_release(release, PINS)
        self.assertRegex(digest, r"^[a-f0-9]{64}$")
        # Post-install generated controls are excluded and preserved by re-sealing.
        (release / ".prepare.lock").touch(mode=0o600)
        (release / "bundle").mkdir(mode=0o700)
        (release / "bundle/STATUS").write_text("fixture\n")
        (release / "bundle/STATUS").chmod(0o600)
        self.assertEqual(self.orchestrator().seal(str(release)), "sealed")
        self.assertEqual(stat.S_IMODE((release / ".prepare.lock").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((release / "bundle/STATUS").stat().st_mode), 0o600)
        self.orchestrator().validate_sealed_release(release, PINS)

    def test_seal_refusals_leave_release_unchanged(self):
        external = self.host / "outside"
        external.write_text("foreign")
        failures = []

        def add(name, release, code, call=None, setup=None):
            failures.append((name, release, code, call, setup))

        def seal_call(release, manifest=None):
            return lambda: self.orchestrator().seal(
                str(release), str(manifest) if manifest is not None else None)

        release = self.create_release("unbuilt", marker=False)
        add("unbuilt", release, 66, seal_call(release))
        release = self.create_release("wrong-tuple", marker_tuple=" ".join(["9" * 40] * 3))
        add("tuple", release, 65, seal_call(release))
        release = self.create_release("missing-artifact", artifacts=False)
        add("artifact", release, 66, seal_call(release))
        release = self.create_release("writable")
        add("writable", release, 65, seal_call(release),
            lambda release=release: (release / "plugin/dist/server/index.js").chmod(0o666))
        release = self.create_release("missing-status", status=False)
        add("status", release, 66, seal_call(release))
        release = self.create_release("bad-status",
                                      status_doc={"state": "finished", "exit_code": 42})
        add("receipt", release, 66, seal_call(release))
        release = self.create_release("escape")
        add("symlink", release, 65, seal_call(release),
            lambda release=release: (release / "link").symlink_to(external))
        release = self.create_release("qualified")
        manifest = self.write_manifest()
        manifest.write_text(manifest.read_text().replace(
            "RELEASE_QUALIFIED=false", "RELEASE_QUALIFIED=true"))
        add("qualified", release, 65, seal_call(release, manifest))
        release = self.create_release("parent")
        add("parent", release, 65, seal_call(release),
            lambda release=release: release.parent.chmod(0o777))
        for name, release, code, call, setup in failures:
            with self.subTest(name=name):
                try:
                    if setup is not None:
                        setup()
                    before = self.snapshot(release)
                    with self.assertRaises(MODULE.OrchestrationError) as error:
                        call()
                    self.assertEqual(error.exception.code, code)
                    self.assertEqual(self.snapshot(release), before)
                finally:
                    release.parent.chmod(0o755)

    def test_seal_interruption_resume(self):
        release = self.create_release()
        seen = []

        def fault(point):
            if point.startswith("after-seal:") and not seen:
                seen.append(point)
                raise Crash(point)

        with self.assertRaises(Crash):
            self.orchestrator(fault=fault).seal(str(release))
        self.assertTrue(seen)
        self.assertEqual(self.orchestrator().seal(str(release)), "sealed")
        self.orchestrator().validate_sealed_release(release, PINS)

    def test_seal_rejects_path_replacement_without_mutating_replacement(self):
        release = self.create_release("seal-race")
        target = release / "plugin/dist/server/index.js"
        replacement = self.host / "replacement-file"
        replacement.write_bytes(b"replacement\n")
        replacement.chmod(0o600)
        replacement_identity = replacement.stat()
        fired = []

        def fault(point):
            if point == "before-seal:" + str(release) and not fired:
                fired.append(point)
                os.replace(replacement, target)

        with self.assertRaises(MODULE.OrchestrationError) as error:
            self.orchestrator(fault=fault).seal(str(release))
        self.assertTrue(fired)
        self.assertEqual(error.exception.code, 65)
        self.assertEqual(target.read_bytes(), b"replacement\n")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(target.stat().st_ino, replacement_identity.st_ino)

    def test_seal_clears_setuid_and_setgid_bits(self):
        release = self.create_release("special-bits")
        cptr = release / "computer/.venv/bin/cptr"
        index = release / "plugin/dist/server/index.js"
        plugin = release / "plugin"
        cptr.chmod(0o6755)
        index.chmod(0o4644)
        plugin.chmod(0o2755)
        self.assertEqual(stat.S_IMODE(cptr.stat().st_mode), 0o6755)
        self.assertEqual(stat.S_IMODE(index.stat().st_mode), 0o4644)
        self.assertEqual(stat.S_IMODE(plugin.stat().st_mode), 0o2755)
        self.assertEqual(self.orchestrator().seal(str(release)), "sealed")
        self.assertEqual(stat.S_IMODE(cptr.stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(index.stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(plugin.stat().st_mode), 0o755)
        for path in (cptr, index, plugin):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o6000, 0)

    def test_build_unprivileged_validation_and_failure(self):
        if os.geteuid() == 0:
            self.skipTest("unprivileged build fixture requires non-root test runner")
        privileged = self.orchestrator(privileged=True)
        release = self.release_path("root-refusal")
        with self.assertRaises(MODULE.OrchestrationError) as error:
            privileged.build(str(release), str(self.base / "releases.env"))
        self.assertEqual(error.exception.code, 77)

        def make_builder(release_path, code=0, create=True, marker=True):
            def run_build(target, manifest):
                if create:
                    self.create_release(release_path.name, marker=marker)
                return code
            return run_build

        built = self.release_path("built")
        orchestrator = self.orchestrator(privileged=False)
        orchestrator.run_build = make_builder(built)
        self.assertEqual(orchestrator.build(str(built), str(self.base / "releases.env")), "built")
        self.assertTrue((built / "build-complete").is_file())

        failed = self.release_path("failed")
        orchestrator = self.orchestrator(privileged=False)
        orchestrator.run_build = make_builder(failed, code=42, marker=False)
        with self.assertRaises(MODULE.OrchestrationError) as error:
            orchestrator.build(str(failed), str(self.base / "releases.env"))
        self.assertEqual(error.exception.code, 42)
        self.assertTrue(failed.is_dir())
        self.assertFalse((failed / "build-complete").exists())

        incomplete = self.release_path("incomplete")
        orchestrator = self.orchestrator(privileged=False)
        orchestrator.run_build = make_builder(incomplete, code=0, marker=False)
        with self.assertRaises(MODULE.OrchestrationError) as error:
            orchestrator.build(str(incomplete), str(self.base / "releases.env"))
        self.assertEqual(error.exception.code, 66)
        existing = self.create_release("existing")
        called = []
        orchestrator = self.orchestrator(privileged=False)
        orchestrator.run_build = lambda target, manifest: called.append(1) or 0
        with self.assertRaises(MODULE.OrchestrationError) as error:
            orchestrator.build(str(existing), str(self.base / "releases.env"))
        self.assertEqual(error.exception.code, 73)
        self.assertEqual(called, [])

    def test_controller_abrupt_exit_retains_build_lock(self):
        import fcntl
        release = self.create_release("controller-death")
        code = """import os, sys, fcntl, subprocess
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_DIRECTORY)
fcntl.flock(fd, fcntl.LOCK_EX)
subprocess.Popen([sys.executable, "-c", "import sys; print('ready', flush=True); sys.stdin.read()"], pass_fds=(fd,))
os._exit(91)
"""
        controller = subprocess.Popen(
            [sys.executable, "-c", code, str(release.parent)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(controller.wait(timeout=10), 91)
            self.assertTrue(select.select([controller.stdout], [], [], 10)[0])
            self.assertEqual(controller.stdout.readline().strip(), "ready")
            with self.assertRaises(MODULE.OrchestrationError) as error:
                self.orchestrator().seal(str(release))
            self.assertEqual(error.exception.code, 75)
        finally:
            controller.stdin.close()
            controller.stdout.read()
            controller.stdout.close()
            controller.wait(timeout=10)
        self.assertEqual(self.orchestrator().seal(str(release)), "sealed")

    def test_seal_refuses_inherited_active_build_lock(self):
        import fcntl
        release = self.create_release("seal-lock")
        fd = os.open(release.parent, os.O_RDONLY | os.O_DIRECTORY)
        child = None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            child = subprocess.Popen(
                [sys.executable, "-c", "import sys; print('ready', flush=True); sys.stdin.read()"],
                pass_fds=(fd,), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            self.assertTrue(select.select([child.stdout], [], [], 10)[0])
            self.assertEqual(child.stdout.readline().strip(), "ready")
            os.close(fd)
            fd = None
            with self.assertRaises(MODULE.OrchestrationError) as error:
                self.orchestrator().seal(str(release))
            self.assertEqual(error.exception.code, 75)
        finally:
            if fd is not None:
                os.close(fd)
            if child is not None:
                child.stdin.close()
                child.wait(timeout=10)
                child.stdout.close()
        self.assertEqual(self.orchestrator().seal(str(release)), "sealed")

    def test_build_concurrent_parent_lock(self):
        if os.geteuid() == 0:
            self.skipTest("unprivileged build fixture requires non-root test runner")
        releases = self.release_path("lock-race").parent
        code = (
            "import fcntl, os, sys; "
            "fd=os.open(sys.argv[1], os.O_RDONLY|os.O_DIRECTORY); "
            "fcntl.flock(fd, fcntl.LOCK_EX); print('ready', flush=True); sys.stdin.read()"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", code, str(releases)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        try:
            self.assertTrue(select.select([child.stdout], [], [], 10)[0])
            self.assertEqual(child.stdout.readline().strip(), "ready")
            orchestrator = self.orchestrator(privileged=False)
            called = []
            orchestrator.run_build = lambda target, manifest: called.append(1) or 0
            with self.assertRaises(MODULE.OrchestrationError) as error:
                orchestrator.build(str(self.release_path("lock-race")),
                                   str(self.base / "releases.env"))
            self.assertEqual(error.exception.code, 75)
            self.assertEqual(called, [])
        finally:
            child.stdin.close()
            child.wait(timeout=10)
            if child.stdout is not None:
                child.stdout.close()

    def test_signed_prebuilt_preparation_and_cache_reuse(self):
        import hashlib, io, tarfile
        for name in ("artifact-download.py","artifact-cache.py","artifact-resume.py","artifact-manifest.py","artifact-archive.py"):
            shutil.copyfile(ONECLICK/name,self.base/name)
            (self.base/name).chmod(0o600)
        key = subprocess.run(["/usr/bin/openssl","genpkey","-algorithm","EC","-pkeyopt","ec_paramgen_curve:P-256"],capture_output=True,check=True).stdout
        fd=os.memfd_create("fixture-key")
        try:
            os.write(fd,key)
            def sign(*args,data=None):
                os.lseek(fd,0,0)
                return subprocess.run(["/usr/bin/openssl",*args],input=data,capture_output=True,check=True,pass_fds=(fd,)).stdout
            path=f"/proc/self/fd/{fd}"
            pub=sign("pkey","-in",path,"-pubout")
            (self.base/"prebuilt-trust.pem").write_bytes(pub)
            (self.base/"prebuilt-trust.sha256").write_text(hashlib.sha256(pub).hexdigest())
            for name in ("prebuilt-trust.pem","prebuilt-trust.sha256"):
                (self.base/name).chmod(0o600)
            buf=io.BytesIO()
            with tarfile.open(fileobj=buf,mode="w:gz") as tar:
                for name in ("computer/.venv/bin/python","computer/.venv/bin/cptr","plugin/dist/server/index.js"):
                    e=tarfile.TarInfo(name)
                    e.mode=0o755
                    e.size=3
                    tar.addfile(e,io.BytesIO(b"abc"))
            payload=buf.getvalue()
            pins={k.lower().removesuffix("_sha"):v for k,v in PINS.items()}
            platform="ubuntu-24.04-amd64"
            blobs={"release.tar.gz":payload,"qualification.json":json.dumps(dict(qualified=True,sources=pins,platform=platform,release_sha256=hashlib.sha256(payload).hexdigest())).encode(),"sbom.json":b'{"bomFormat":"CycloneDX","components":[{"name":"fixture"}]}'}
            import http.server
            from artifact_test_support import tls_server
            requests = []
            class Handler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass
                def do_GET(self):
                    name = self.path.lstrip("/")
                    if name not in blobs:
                        self.send_error(404)
                        return
                    requests.append(name)
                    data = blobs[name]
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
            orch=self.orchestrator()
            with tls_server(Handler) as port, patch("platform.freedesktop_os_release",return_value={"ID":"ubuntu","VERSION_ID":"24.04"}),patch("platform.machine",return_value="x86_64"):
                raw=json.dumps(dict(version=1,platform=platform,sources=pins,qualified=True,artifacts=[dict(name=n,url=f"https://127.0.0.1:{port}/"+n,size=len(b),sha256=hashlib.sha256(b).hexdigest()) for n,b in blobs.items()])).encode()
                sig=sign("dgst","-sha256","-sign",path,data=raw)
                # The private cross-device fixture mounts a real tmpfs at the
                # release destination. Refuse an impossible expansion budget
                # on that filesystem before any transfer or extraction.
                target_parent = self.release_path().parent
                if target_parent.stat().st_dev != self.state_dir.stat().st_dev:
                    capacity_cache = self.state_dir / "capacity-cache"
                    capacity_cache.mkdir(mode=0o700)
                    space = os.statvfs(target_parent)
                    impossible = space.f_bavail * space.f_frsize + 1
                    downloader = orch._load_path("capacity_download", "artifact-download.py")
                    with self.assertRaisesRegex(ValueError, "Insufficient staging disk space"):
                        downloader.prepare_authenticated(
                            capacity_cache, target_parent / "oversize", raw, sig, pub,
                            hashlib.sha256(pub).hexdigest(), pins, max_bytes=impossible,
                        )
                    self.assertEqual(requests, [])
                    self.assertEqual(list(capacity_cache.iterdir()), [])
                    self.assertFalse((target_parent / "oversize").exists())
                for attempt in range(2):
                    stage=Path(orch.prepare_prebuilt(str(self.release_path()),raw,sig))
                    receipt=json.loads((stage/"preparation.json").read_text())
                    self.assertEqual(receipt["provenance"],"authenticated_prebuilt")
                    self.assertEqual(receipt["artifact_digest"],orch.adapter_module().artifact_digest(stage/"release",orch.root_uid))
                    self.assertEqual(orch.verify_prebuilt_stage(stage,self.release_path()),receipt)
                    (stage/"release/computer/.venv/bin/python").write_bytes(b"changed")
                    with self.assertRaises(MODULE.OrchestrationError):
                        orch.verify_prebuilt_stage(stage,self.release_path())
                    self.assertNotEqual(receipt["artifact_digest"],orch.adapter_module().artifact_digest(stage/"release",orch.root_uid))
                    (stage/"release/computer/.venv/bin/python").write_bytes(b"abc")
                    self.assertEqual(receipt["manifest_sha256"],hashlib.sha256(raw).hexdigest())
                    self.assertEqual((stage/"manifest.sig").read_bytes(),sig)
                    self.assertEqual((stage/"release/computer/.venv/bin/python").read_bytes(),b"abc")
                    self.assertFalse(self.release_path().exists())
                    self.assertEqual(all(t["cache_hit"] for t in receipt["transfers"]),bool(attempt))
                    self.assertEqual(sorted(requests), sorted(blobs))
                # A separate installer process must exclude both authenticated
                # preparation/extraction and publication, not just downloads.
                lock_code = ("import fcntl,os,sys; fd=os.open(sys.argv[1],os.O_RDWR); "
                             "fcntl.flock(fd,fcntl.LOCK_EX); print('ready',flush=True); sys.stdin.read()")
                holder = subprocess.Popen(
                    [sys.executable, "-c", lock_code, str(orch.global_lock_path)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                )
                try:
                    self.assertTrue(select.select([holder.stdout], [], [], 10)[0])
                    self.assertEqual(holder.stdout.readline().strip(), "ready")
                    before = sorted(p.name for p in self.state_dir.iterdir())
                    for operation in (
                        lambda: orch.prepare_prebuilt(str(self.release_path("concurrent")), raw, sig),
                        lambda: orch.publish_prebuilt(stage, str(self.release_path())),
                    ):
                        with self.assertRaises(MODULE.OrchestrationError) as locked:
                            operation()
                        self.assertEqual(locked.exception.code, 75)
                    self.assertEqual(sorted(p.name for p in self.state_dir.iterdir()), before)
                    self.assertFalse(self.release_path().exists())
                    self.assertFalse(self.release_path("concurrent").exists())
                    self.assertEqual(sorted(requests), sorted(blobs))
                finally:
                    holder.stdin.close()
                    holder.wait(timeout=10)
                    holder.stdout.close()
                # Exercise real signature verification, not a mocked verifier.
                (stage/"manifest.sig").write_bytes(b"forged")
                with self.assertRaises((ValueError, MODULE.OrchestrationError)):
                    orch.publish_prebuilt(stage,str(self.release_path()))
                self.assertFalse(self.release_path().exists())
                (stage/"manifest.sig").write_bytes(sig)
                with self.assertRaises(MODULE.OrchestrationError):
                    orch.publish_prebuilt(stage,str(self.release_path("wrong-destination")))
                self.assertFalse(self.release_path("wrong-destination").exists())
                forged = dict(receipt, provenance="source_build")
                (stage/"preparation.json").write_text(json.dumps(forged))
                with self.assertRaises(MODULE.OrchestrationError):
                    orch.publish_prebuilt(stage,str(self.release_path()))
                (stage/"preparation.json").write_text(json.dumps(receipt))
                # Kill only the isolated fixture child after the actual rename.
                import signal
                # Recreate the same isolated orchestrator in a fresh interpreter;
                # never fork the threaded TLS fixture.
                program = """
import importlib.util,os,signal,sys
from pathlib import Path
from unittest.mock import patch
spec=importlib.util.spec_from_file_location("orchestrator",sys.argv[1])
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
orch=module.DevelopmentOrchestrator(Path(sys.argv[2]),Path(sys.argv[3]),int(sys.argv[4]),int(sys.argv[5]),privileged=True)
original=orch.verify_prebuilt_stage
def interrupted(*args,**kwargs):
    if kwargs.get("published"):
        os.kill(os.getpid(),signal.SIGKILL)
    return original(*args,**kwargs)
with patch.object(orch,"verify_prebuilt_stage",side_effect=interrupted),patch("platform.freedesktop_os_release",return_value={"ID":"ubuntu","VERSION_ID":"24.04"}),patch("platform.machine",return_value="x86_64"):
    orch.publish_prebuilt(Path(sys.argv[6]),sys.argv[7])
raise SystemExit(91)
"""
                child = subprocess.run([sys.executable,"-B","-c",program,str(ONECLICK/"development-orchestrator.py"),
                                        str(self.base),str(self.host),str(self.uid),str(self.gid),
                                        str(stage),str(self.release_path())],timeout=20)
                self.assertEqual(child.returncode,-signal.SIGKILL)
                self.assertTrue(self.release_path().is_dir())
                published=Path(orch.publish_prebuilt(stage,str(self.release_path())))
                self.assertEqual(published,self.release_path())
                # Replay after publication must authenticate the existing release.
                self.assertEqual(orch.publish_prebuilt(stage,str(published)),str(published))
                (stage/"manifest.sig").write_bytes(b"forged")
                with self.assertRaises((ValueError, MODULE.OrchestrationError)):
                    orch.publish_prebuilt(stage,str(published))
                (stage/"manifest.sig").write_bytes(sig)

                self.assertEqual(orch.adapter_module().artifact_digest(published,orch.root_uid),receipt["artifact_digest"])
                self.assertFalse((published/"build-complete").exists())
                self.assertTrue((stage/"manifest.sig").exists())
                self.assertEqual(orch.validate_sealed_release(published,PINS),receipt["artifact_digest"])
                # Redirect only host location and constructor boundaries.
                # Both consumers still execute the actual signature verifier.
                adapter = runpy.run_path(str(self.base/"installer-resource-adapters.py"))
                shutil.copyfile(ONECLICK/"bundle_integrity.py", self.base/"bundle_integrity.py")
                (self.base/"bundle_integrity.py").chmod(0o600)
                integrity = runpy.run_path(str(self.base/"bundle_integrity.py"))
                def fixture_path(value):
                    value = Path(value)
                    if str(value) in ("/opt", "/opt/cptr", "/opt/cptr/releases", "/var/lib/cptr-oneclick"):
                        return self.host / str(value).lstrip("/")
                    return value
                from unittest.mock import patch as mock_patch
                adapter_globals = adapter["release_tuple"].__globals__
                integrity_globals = integrity["prebuilt_binding"].__globals__
                original_run_path = runpy.run_path
                def fixture_run_path(path, *args, **kwargs):
                    if Path(path).name == "development-orchestrator.py":
                        return {"DevelopmentOrchestrator": lambda *a, **k: orch}
                    return original_run_path(path, *args, **kwargs)
                with mock_patch.dict(adapter_globals, {"Path": fixture_path, "trusted": orch.check_release_parents}), mock_patch.dict(integrity_globals, {"Path": fixture_path}), mock_patch("runpy.run_path", side_effect=fixture_run_path):
                    # The adapter's ownership check is mapped to the fixture UID.
                    with mock_patch.dict(adapter_globals, {"trusted": lambda path: self.assertEqual(path.stat().st_uid, self.uid)}):
                        self.assertEqual(adapter["release_tuple"](published), TUPLE)
                        self.assertEqual(integrity["build_binding"](published), "authenticated_prebuilt:"+receipt["artifact_digest"])
                        (stage/"manifest.sig").write_bytes(b"forged")
                        for consumer in (adapter["release_tuple"], integrity["build_binding"]):
                            with self.assertRaises((ValueError, MODULE.OrchestrationError)):
                                consumer(published)
                        (stage/"manifest.sig").write_bytes(sig)
                (published/"computer/.venv/bin/python").write_bytes(b"mutated")
                with self.assertRaises(MODULE.OrchestrationError):
                    orch.validate_sealed_release(published,PINS)


        finally:
            os.close(fd)

    def test_prebuilt_publish_refuses_existing_release_without_mutation(self):
        """Verified prebuilt publication must never replace an existing build."""
        existing = self.create_release("release")
        before = self.snapshot(existing)
        orch = self.orchestrator()
        # Fail closed before reading or moving an authenticated stage.
        with patch.object(orch, "verify_prebuilt_stage", return_value={"artifact_digest": "a" * 64}):
            with self.assertRaises(FileExistsError):
                orch.publish_prebuilt(self.state_dir / ("prebuilt-" + "a" * 32), str(existing))
        self.assertEqual(before, self.snapshot(existing))
        self.assertFalse(list(self.state_dir.glob("sealed-prebuilt-*")))

    def test_prebuilt_publish_rejects_forged_receipt_and_wrong_destination(self):
        orch = self.orchestrator()
        staged = self.state_dir / ("prebuilt-" + "a" * 32)
        staged.mkdir(mode=0o700)
        with self.assertRaises((MODULE.OrchestrationError, FileNotFoundError)):
            orch.publish_prebuilt(staged, str(self.release_path("mismatch")))
        self.assertFalse(self.release_path("mismatch").exists())
        self.assertFalse(list(self.state_dir.glob("sealed-prebuilt-*")))
        with self.assertRaisesRegex(MODULE.OrchestrationError, "Release path"):
            orch.publish_prebuilt(staged, str(self.host / "tmp/release"))

    def test_prebuilt_cross_device_staging_refuses_unsafe_absolute_links(self):
        """Source links must not become machine-specific after relocation."""
        orch = self.orchestrator()
        stage = self.state_dir / ("prebuilt-" + "b" * 32)
        stage.mkdir(mode=0o700)
        candidate = stage / "release"
        candidate.mkdir(mode=0o700)
        (candidate / "absolute").symlink_to("/etc/passwd")
        release = self.release_path("cross-device")
        original_stat = Path.stat
        with patch.object(orch, "verify_prebuilt_stage", return_value={"artifact_digest": "a" * 64}), \
             patch.object(Path, "stat", autospec=True) as fs_stat:
            # Check the same guard that runs only for cross-filesystem staging
            # without modifying or creating a real additional filesystem.
            from types import SimpleNamespace
            def on_stat(path, *args, **kwargs):
                info = original_stat(path, *args, **kwargs)
                if Path(path) == release.parent:
                    return os.stat_result((info.st_mode, info.st_ino, info.st_dev + 1, info.st_nlink, info.st_uid, info.st_gid, info.st_size, info.st_atime, info.st_mtime, info.st_ctime))
                return info
            fs_stat.side_effect = on_stat
            with self.assertRaisesRegex(MODULE.OrchestrationError, "not relocatable"):
                orch.publish_prebuilt(stage, str(release))
        self.assertFalse(release.exists())

    def test_prebuilt_cross_device_verified_copy_and_no_replace(self):
        """Exercise the actual cross-device copy branch with a private fixture."""
        candidate = self.state_dir / ("prebuilt-" + "c" * 32) / "release"
        candidate.mkdir(parents=True, mode=0o700)
        for sub in ("computer", "computer/.venv", "computer/.venv/bin",
                    "plugin", "plugin/dist", "plugin/dist/server"):
            (candidate / sub).mkdir(mode=0o700)
        for name, mode in (("computer/.venv/bin/python", 0o700),
                           ("computer/.venv/bin/cptr", 0o700),
                           ("plugin/dist/server/index.js", 0o600)):
            (candidate / name).write_bytes(b"fixture")
            (candidate / name).chmod(mode)
        original = Path.stat
        release = self.release_path("crossfs-good")
        orch = self.orchestrator()
        expected = orch.adapter_module().artifact_digest(candidate, self.uid)
        # Force only the branch-selection stat to report distinct volumes.
        # All writes remain in the test's own isolated TemporaryDirectory.
        def stat_different(path, *args, **kwargs):
            actual = original(path, *args, **kwargs)
            if Path(path) == release.parent and kwargs.get("follow_symlinks", True):
                return os.stat_result((actual.st_mode, actual.st_ino, actual.st_dev + 1,
                                       actual.st_nlink, actual.st_uid, actual.st_gid,
                                       actual.st_size, actual.st_atime, actual.st_mtime,
                                       actual.st_ctime))
            return actual
        with patch.object(orch, "verify_prebuilt_stage", return_value={"artifact_digest": expected}), \
             patch.object(Path, "stat", autospec=True, side_effect=stat_different):
            result = orch.publish_prebuilt(candidate.parent, str(release))
        self.assertEqual(result, str(release))
        self.assertEqual(orch.adapter_module().artifact_digest(release, self.uid), expected)
        self.assertTrue((candidate / "computer/.venv/bin/python").exists())
        with patch.object(orch, "verify_prebuilt_stage", return_value={"artifact_digest": expected}):
            self.assertEqual(orch.publish_prebuilt(candidate.parent, str(release)), str(release))

    def test_prebuilt_cross_device_real_tmpfs_publication(self):
        """Real EXDEV source on tmpfs, using private test trees only."""
        import tempfile
        shm = Path("/dev/shm")
        if not shm.is_dir() or shm.stat().st_dev == self.release_path().parent.stat().st_dev:
            self.skipTest("No independent temporary filesystem available")
        with tempfile.TemporaryDirectory(prefix="cptr-exdev-fixture-", dir=shm) as temp:
            stage = Path(temp) / ("prebuilt-" + "d" * 32)
            stage.mkdir(mode=0o700)
            candidate = stage / "release"
            candidate.mkdir(mode=0o700)
            for sub in ("computer", "computer/.venv", "computer/.venv/bin",
                        "plugin", "plugin/dist", "plugin/dist/server"):
                (candidate / sub).mkdir(mode=0o700)
            for name, mode in (("computer/.venv/bin/python", 0o700),
                               ("computer/.venv/bin/cptr", 0o700),
                               ("plugin/dist/server/index.js", 0o600)):
                (candidate / name).write_bytes(b"same-device-independent")
                (candidate / name).chmod(mode)
            release = self.release_path("crossfs-real")
            orch = self.orchestrator()
            expected = orch.adapter_module().artifact_digest(candidate, self.uid)
            with patch.object(orch, "verify_prebuilt_stage", return_value={"artifact_digest": expected}):
                self.assertEqual(orch.publish_prebuilt(stage, str(release)), str(release))
            self.assertTrue(release.is_dir())
            self.assertEqual(orch.adapter_module().artifact_digest(release, self.uid), expected)
            self.assertTrue(candidate.is_dir())

    def test_local_source_manifest_requires_explicit_complete_development_binding(self):
        shutil.copyfile(ONECLICK / "local-source-bundle.py", self.base / "local-source-bundle.py")
        (self.base / "local-source-bundle.py").chmod(0o600)
        orch = self.orchestrator()
        known = orch.read_manifest(self.base / "releases.env")
        self.assertNotIn("LOCAL_SOURCE_BUNDLES", known)
        fields = {name + "_BUNDLE_SHA256": "a"*64 for name in ("BACKEND", "PLUGIN", "EXTENSION")}
        good = self.write_manifest(LOCAL_SOURCE_BUNDLES="true", **fields)
        self.assertEqual(orch.read_manifest(good)["BACKEND_BUNDLE_SHA256"], "a"*64)
        for extra in ({"LOCAL_SOURCE_BUNDLES": "true"},
                      {"BACKEND_BUNDLE_SHA256": "a"*64},
                      {"LOCAL_SOURCE_BUNDLES": "false", **fields},
                      {"LOCAL_SOURCE_BUNDLES": "true", **fields, "UNKNOWN_BUNDLE_SHA256": "a"*64}):
            with self.subTest(extra=extra):
                rejected = self.write_manifest(**extra)
                with self.assertRaisesRegex(MODULE.OrchestrationError, "local development source binding"):
                    orch.read_manifest(rejected)

    def test_prebuilt_requires_provisioned_trust(self):
        orch = self.orchestrator()
        with self.assertRaises(FileNotFoundError):
            orch.prepare_prebuilt(str(self.release_path()), b"{}", b"bad")
        self.assertFalse(self.release_path().exists())
        self.assertFalse(list(self.state_dir.glob("prebuilt-*")))

    def test_install_refuses_unbuilt_release_before_adapter(self):
        calls = []
        release = self.create_release("unbuilt-install", marker=False)
        runner = self.install_runner(self.host / "work-unbuilt", calls=calls)
        with self.assertRaises(MODULE.OrchestrationError) as error:
            self.orchestrator(install_runner=runner).install(
                "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        self.assertEqual(error.exception.code, 66)
        self.assertEqual(calls, [])

        release = self.create_release("writable-install")
        (release / "plugin/dist/server/index.js").chmod(0o666)
        with self.assertRaises(MODULE.OrchestrationError) as error:
            self.orchestrator(install_runner=runner).install(
                "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        self.assertEqual(error.exception.code, 65)
        self.assertEqual(calls, [])

    def test_install_global_lock_contention_and_state_trust(self):
        release = self.sealed_release("locked-install")
        calls = []
        runner = self.install_runner(self.host / "work-locked", calls=calls)
        lock = self.host / "var/lib/.cptr-installer.lock"
        lock.touch(mode=0o600)
        code = (
            "import fcntl, os, sys; "
            "fd=os.open(sys.argv[1], os.O_RDWR); "
            "fcntl.flock(fd, fcntl.LOCK_EX); print('ready', flush=True); sys.stdin.read()"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", code, str(lock)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        try:
            self.assertTrue(select.select([child.stdout], [], [], 10)[0])
            self.assertEqual(child.stdout.readline().strip(), "ready")
            with self.assertRaises(MODULE.OrchestrationError) as error:
                self.orchestrator(install_runner=runner).install(
                    "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST)
            self.assertEqual(error.exception.code, 75)
            self.assertEqual(calls, [])
        finally:
            child.stdin.close()
            child.wait(timeout=10)
            if child.stdout is not None:
                child.stdout.close()
        self.state_dir.chmod(0o755)
        with self.assertRaises(MODULE.OrchestrationError) as error:
            self.orchestrator(install_runner=runner).install(
                "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        self.assertEqual(error.exception.code, 66)
        self.state_dir.chmod(0o700)

    def test_install_resume_and_journal_binding(self):
        release = self.sealed_release("install-resume")
        work = self.host / "work-resume"
        state = {"fault": "recorded:bundle"}

        def fault(point):
            if point == state["fault"]:
                state["fault"] = None
                raise Crash(point)

        orchestrator = self.orchestrator(install_runner=self.install_runner(work, fault))
        with self.assertRaises(Crash):
            orchestrator.install("fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        journal = self.state_dir / "installer.json"
        self.assertTrue(journal.is_file())
        self.assertEqual(json.loads(journal.read_text())["phase"], "applying")
        before = journal.read_bytes()
        resume = self.orchestrator(install_runner=self.install_runner(work))
        self.assertEqual(resume.install("status", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "applying")
        with self.assertRaises(Exception):
            resume.install("verify", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        self.assertEqual(journal.read_bytes(), before)
        self.assertEqual(resume.install("resume", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "committed")
        self.assertEqual(resume.install("verify", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "committed")
        for name in ("toolchain", "host", "database", "bundle", "units"):
            self.assertEqual((work / name).read_bytes(), b"resource")
        # Content change after commit is detected and never rewrites the journal.
        (release / "plugin/dist/server/index.js").write_text("// changed\n")
        before = journal.read_bytes()
        with self.assertRaises(Exception):
            resume.install("resume", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        self.assertEqual(journal.read_bytes(), before)

    def test_qualify_explicit_stage_verify_and_failure(self):
        release = self.sealed_release("qualify-stage")
        work = self.host / "work-qualify"
        installer = self.orchestrator(install_runner=self.install_runner(work))
        self.assertEqual(installer.install("fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "committed")
        systemd = FakeSystemd()
        orchestrator, _, probe_calls = self.qualify_orchestrator(
            systemd, install_runner=self.install_runner(work))
        self.assertEqual(orchestrator.qualify("status", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "none")
        self.assertEqual(orchestrator.qualify("fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "qualified")
        self.assertEqual(orchestrator.runner_calls, ["verify"])
        self.assertEqual(systemd.states, {u: "active" for u in systemd.states})
        self.assertFalse(any(call[1] == "enable" for call in systemd.calls))
        self.assertEqual(orchestrator.qualify("verify", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "qualified")
        self.assertEqual(orchestrator.runner_calls, ["verify"])
        self.assertEqual(len(probe_calls), 2)
        journal = self.state_dir / "qualification.json"
        before = journal.read_bytes()
        systemd.states["cptr-mcp.service"] = "inactive"
        with self.assertRaises(MODULE.OrchestrationError) as error:
            orchestrator.qualify("verify", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        self.assertEqual(error.exception.code, 73)
        self.assertEqual(journal.read_bytes(), before)
        systemd.states["cptr-mcp.service"] = "active"
        with self.assertRaises(MODULE.OrchestrationError) as error:
            orchestrator.qualify("fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        self.assertEqual(error.exception.code, 73)

    def test_qualify_resume_with_active_unit_skips_nonquiescent_verify(self):
        release = self.sealed_release("qualify-active-resume")
        work = self.host / "work-active-resume"
        installer = self.orchestrator(install_runner=self.install_runner(work))
        self.assertEqual(installer.install("fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "committed")
        binding = installer.manifest_binding(release, NODE, NODE_DIGEST, UV_DIGEST)
        journal = self.state_dir / "qualification.json"
        journal.write_text(json.dumps({
            "version": 1,
            "id": "a" * 32,
            "binding": binding,
            "phase": "applying",
            "started": ["cptr-backend.service"],
        }, sort_keys=True))
        journal.chmod(0o600)
        systemd = FakeSystemd()
        systemd.states["cptr-backend.service"] = "active"
        orchestrator, _, _ = self.qualify_orchestrator(systemd)
        self.assertEqual(orchestrator.qualify(
            "resume", str(release), NODE, NODE_DIGEST, UV_DIGEST), "qualified")
        self.assertEqual(orchestrator.runner_calls, [])
        self.assertEqual(systemd.states, {u: "active" for u in systemd.states})
    def test_qualify_requires_committed_installer(self):
        no_install = self.sealed_release("qualify-no-install")
        orchestrator2, systemd2, _ = self.qualify_orchestrator()
        for mode in ("fresh", "resume", "verify"):
            with self.subTest(mode=mode):
                with self.assertRaises(MODULE.OrchestrationError) as error:
                    orchestrator2.qualify(mode, str(no_install), NODE, NODE_DIGEST, UV_DIGEST)
                self.assertEqual(error.exception.code, 66)
        self.assertEqual(orchestrator2.runner_calls, [])
        self.assertEqual(orchestrator2.qualify("status", str(no_install),
                                               NODE, NODE_DIGEST, UV_DIGEST), "none")
        self.assertEqual(systemd2.calls, [])
        self.assertFalse((self.state_dir / "qualification.json").exists())

    def test_report_distinguishes_credential_and_consent_stages(self):
        release = self.sealed_release("report-release")
        installer = self.orchestrator(install_runner=self.install_runner(self.host / "work-report"))
        installer.install("fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        systemd = FakeSystemd()
        orchestrator, _, probe_calls = self.qualify_orchestrator(
            systemd, install_runner=self.install_runner(self.host / "work-report"))
        lines = dict(
            line.split("=", 1)
            for line in orchestrator.report(
                str(release), NODE, NODE_DIGEST, UV_DIGEST).splitlines()
        )
        self.assertEqual(lines["install"], "committed")
        self.assertEqual(lines["local_backend_mcp"], "none")
        self.assertEqual(lines["qualification_scope"], "local_backend_mcp_only")
        self.assertNotIn("qualification", lines)
        self.assertIn("NOT_QUALIFIED", lines["chatgpt"])
        self.assertIn("NOT_QUALIFIED", lines["tunnel"])
        self.assertIn("no live tunnel connectivity is verified", lines["tunnel"])
        self.assertIn("NOT_QUALIFIED", lines["browser"])
        self.assertIn("NOT_QUALIFIED", lines["plugin"])
        self.assertIn("NOT_QUALIFIED", lines["production"])
        self.assertIn("RELEASE_QUALIFIED remains false", lines["production"])
        self.assertEqual(systemd.calls, [])
        self.assertEqual(probe_calls, [])
        orchestrator.qualify("fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        lines2 = dict(
            line.split("=", 1)
            for line in orchestrator.report(
                str(release), NODE, NODE_DIGEST, UV_DIGEST).splitlines()
        )
        self.assertEqual(lines2["local_backend_mcp"], "qualified")
        self.assertIn("NOT_QUALIFIED", lines2["chatgpt"])
        self.assertIn("NOT_QUALIFIED", lines2["tunnel"])
        self.assertNotIn("chatgpt=qualified", lines2)
        self.assertNotIn("tunnel=qualified", lines2)

    def test_exact_end_to_end_fixture_acceptance(self):
        if os.geteuid() == 0:
            self.skipTest("unprivileged build acceptance fixture requires non-root runner")
        release = self.release_path("acceptance")
        builder = self.orchestrator(privileged=False)
        builder.run_build = lambda target, manifest: (
            self.create_release("acceptance"), 0)[1]
        self.assertEqual(builder.build(str(release), str(self.base / "releases.env")), "built")
        sealer = self.orchestrator()
        self.assertEqual(sealer.seal(str(release)), "sealed")
        work = self.host / "work-acceptance"
        runner = self.install_runner(work)
        installer = self.orchestrator(install_runner=runner)
        self.assertEqual(installer.install("fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "committed")
        self.assertEqual(installer.install("verify", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "committed")
        systemd = FakeSystemd()
        qualifier, _, _ = self.qualify_orchestrator(systemd, install_runner=runner)
        self.assertEqual(qualifier.qualify("fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "qualified")
        self.assertEqual(qualifier.qualify("verify", str(release), NODE, NODE_DIGEST, UV_DIGEST),
                         "qualified")
        report = qualifier.report(str(release), NODE, NODE_DIGEST, UV_DIGEST)
        self.assertIn("install=committed", report)
        self.assertIn("local_backend_mcp=qualified", report)
        self.assertIn("qualification_scope=local_backend_mcp_only", report)
        self.assertIn("chatgpt=NOT_QUALIFIED", report)
        self.assertIn("tunnel=NOT_QUALIFIED", report)
        self.assertNotIn("qualification=qualified", report)
        self.assertNotIn("chatgpt=qualified", report)
        self.assertNotIn("tunnel=qualified", report)
        self.assertIn("no live tunnel connectivity is verified", report)
        self.assertFalse(any(call[1] == "enable" for call in systemd.calls))

    def test_default_installer_uses_actual_adapter_script_and_lock_fd(self):
        release = self.sealed_release("default-adapter")
        captured = []

        def fake_run(command, **kwargs):
            fd = kwargs["pass_fds"][0]
            info = os.fstat(fd)
            self.assertTrue(stat.S_ISREG(info.st_mode))
            captured.append((list(command), dict(kwargs)))
            return subprocess.CompletedProcess(command, 0, "committed\n", "")

        with patch.object(MODULE.subprocess, "run", side_effect=fake_run):
            result = self.orchestrator().install(
                "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        self.assertEqual(result, "committed")
        self.assertEqual(len(captured), 1)
        command, kwargs = captured[0]
        self.assertEqual(command[:3], [
            "/usr/bin/python3", "-I",
            str(self.base / "installer-resource-adapters.py"),
        ])
        self.assertEqual(command[3:], [
            "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST])
        self.assertEqual(
            kwargs["env"]["CPTR_INSTALLER_LOCK_FD"], str(kwargs["pass_fds"][0]))
        self.assertEqual(kwargs["pass_fds"], tuple(kwargs["pass_fds"]))
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])

    def test_qualify_refuses_unprivileged_before_host_action(self):
        release = self.sealed_release("unprivileged-qualify")
        systemd = FakeSystemd()
        orchestrator = MODULE.DevelopmentOrchestrator(
            self.base, self.host, self.uid, self.gid, privileged=False,
            systemctl_runner=systemd, probe=lambda: None,
            verify_installed=lambda release: None, verify_config=lambda: None,
        )
        with self.assertRaises(MODULE.OrchestrationError) as error:
            orchestrator.qualify(
                "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST)
        self.assertEqual(error.exception.code, 77)
        self.assertEqual(systemd.calls, [])
        self.assertFalse((self.state_dir / "qualification.json").exists())

    def test_unified_development_entry_keeps_local_activation_separate(self):
        release = self.sealed_release("development-entry")
        work = self.host / "work-development-entry"
        runner = self.install_runner(work)
        fake = FakeSystemd()
        orchestrator, systemd, probes = self.qualify_orchestrator(
            fake, install_runner=runner
        )
        with self.assertRaises(Exception):
            orchestrator.development_entry(
                "verify", str(release), NODE, NODE_DIGEST, UV_DIGEST
            )
        result = orchestrator.development_entry(
            "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST
        )
        self.assertIn("install=committed", result)
        self.assertIn("local_backend_mcp=none", result)
        self.assertIn("chatgpt=NOT_QUALIFIED", result)
        self.assertEqual(systemd.calls, [])
        self.assertEqual(probes, [])
        with self.assertRaises(Exception):
            orchestrator.development_entry(
                "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST
            )
        result = orchestrator.development_entry(
            "resume", str(release), NODE, NODE_DIGEST, UV_DIGEST
        )
        self.assertIn("install=committed", result)
        self.assertIn("local_backend_mcp=none", result)
        self.assertIn("install=committed", orchestrator.development_entry(
            "verify", str(release), NODE, NODE_DIGEST, UV_DIGEST
        ))
        self.assertIn("install=committed", orchestrator.development_entry(
            "status", str(release), NODE, NODE_DIGEST, UV_DIGEST
        ))
        self.assertEqual(systemd.calls, [])
        self.assertEqual(probes, [])

    def test_development_pipeline_order_and_guarded_activation(self):
        release = self.release_path("pipeline")
        events = []
        work = self.host / "work-pipeline"
        runner = self.install_runner(work)
        systemd = FakeSystemd()
        orchestrator, _, _ = self.qualify_orchestrator(
            systemd, install_runner=runner
        )
        def bootstrap():
            events.append("bootstrap")
        def builder(path, manifest):
            events.append("build")
            self.assertEqual(path, str(release))
            self.assertEqual(Path(manifest), self.base / "releases.env")
            self.create_release("pipeline")
        def sealer(path):
            events.append("seal")
            self.orchestrator().seal(path)
        result = orchestrator.development_pipeline(
            "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST,
            bootstrap=bootstrap, builder=builder, sealer=sealer,
        )
        self.assertEqual(events, ["bootstrap", "build", "seal"])
        self.assertIn("install=committed", result)
        self.assertIn("local_backend_mcp=none", result)
        self.assertEqual(systemd.calls, [])
        self.assertIn("install=committed", orchestrator.development_pipeline(
            "resume", str(release), NODE, NODE_DIGEST, UV_DIGEST,
        ))
        self.assertIn("install=committed", orchestrator.development_pipeline(
            "verify", str(release), NODE, NODE_DIGEST, UV_DIGEST,
        ))
        with self.assertRaises(MODULE.OrchestrationError) as exc:
            orchestrator.development_pipeline(
                "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST,
                bootstrap=bootstrap, builder=builder, sealer=sealer,
            )
        self.assertEqual(exc.exception.code, 73)
        self.assertEqual(events, ["bootstrap", "build", "seal"])

    def test_development_pipeline_requires_explicit_stages_before_mutation(self):
        release = self.release_path("missing-pipeline")
        orchestrator, systemd, _ = self.qualify_orchestrator()
        with self.assertRaises(MODULE.OrchestrationError) as exc:
            orchestrator.development_pipeline(
                "fresh", str(release), NODE, NODE_DIGEST, UV_DIGEST,
            )
        self.assertEqual(exc.exception.code, 64)
        self.assertFalse(release.exists())
        self.assertEqual(systemd.calls, [])

    def test_unified_entry_invalid_mode_refuses_before_mutation(self):
        orchestrator = self.orchestrator()
        with self.assertRaises(MODULE.OrchestrationError) as error:
            orchestrator.development_entry(
                "unsafe", "/opt/cptr/releases/test", NODE, NODE_DIGEST, UV_DIGEST
            )
        self.assertEqual(error.exception.code, 64)

    def test_prebuilt_cli_guards(self):
        for command, args in (("prepare-prebuilt", ["release", "manifest", "signature"]),
                              ("publish-prebuilt", ["stage", "release"])):
            self.assertEqual(MODULE.parse_args([command, *args]), (command, args))
            with self.assertRaises(MODULE.OrchestrationError):
                MODULE.parse_args([command, *args[:-1]])
            if os.geteuid() != 0:
                result = subprocess.run(["/bin/bash", str(REPO / "install.sh"),
                    "--development-orchestrate", command, *args],
                    capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 77)

    def test_cli_dispatch_and_usage(self):
        result = subprocess.run(
            ["/bin/bash", str(REPO / "install.sh"), "--development-orchestrate"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 64)
        result = subprocess.run(
            ["/bin/bash", str(REPO / "install.sh"), "--development-orchestrate", "invalid"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 64)
        if os.geteuid() != 0:
            result = subprocess.run(
                ["/bin/bash", str(REPO / "install.sh"), "--development-orchestrate",
                 "seal", "/opt/cptr/releases/test"],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 77)


if __name__ == "__main__":
    unittest.main()
