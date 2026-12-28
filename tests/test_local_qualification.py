"""Durable local backend/MCP qualification transaction tests."""
import importlib.util
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ONECLICK = Path(__file__).resolve().parents[1] / "oneclick"
SPEC = importlib.util.spec_from_file_location(
    "local_qualification", ONECLICK / "local-qualification-transaction.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

BINDING = {
    "release": "/opt/cptr/releases/test",
    "node": "22.1.0",
    "node_digest": "a" * 64,
    "uv_digest": "b" * 64,
    "release_tuple": " ".join(["1" * 40, "2" * 40, "3" * 40]),
    "artifact_digest": "c" * 64,
}


class Crash(Exception):
    pass


class FakeSystemd:
    def __init__(self):
        self.states = {unit: "inactive" for unit in MODULE.UNITS}
        self.load = {unit: "loaded" for unit in MODULE.UNITS}
        self.user = {unit: "cptr" for unit in MODULE.UNITS}
        self.enabled = {unit: "disabled" for unit in MODULE.UNITS}
        self.calls = []
        self.fail_start = set()
        self.fail_stop = set()

    def __call__(self, command):
        self.calls.append(list(command))
        if command[0] != "systemctl":
            raise AssertionError(f"Unexpected command: {command}")
        action = command[1]
        if action == "show":
            prop, unit = command[3], command[5]
            if prop == "LoadState":
                return self.load[unit]
            if prop == "ActiveState":
                return self.states[unit]
            if prop == "User":
                return self.user[unit]
            if prop == "UnitFileState":
                return self.enabled[unit]
            raise AssertionError(prop)
        if action == "start":
            unit = command[2]
            if unit in self.fail_start:
                raise subprocess.CalledProcessError(1, command)
            if self.states[unit] != "inactive":
                raise AssertionError("start on active unit")
            self.states[unit] = "active"
            return ""
        if action == "stop":
            unit = command[2]
            if unit in self.fail_stop:
                raise subprocess.CalledProcessError(1, command)
            self.states[unit] = "inactive"
            return ""
        raise AssertionError(f"Unexpected systemctl action: {command}")


class QualificationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.config = self.root / "config"
        self.units = self.root / "units"
        for path in (self.state, self.config, self.units):
            path.mkdir(mode=0o700)
        self.systemd = FakeSystemd()
        self.probe_calls = []
        self.probe_error = None
        self.fault_point = None
        self.binding = dict(BINDING)

    def probe(self):
        self.probe_calls.append(1)
        if self.probe_error is not None:
            raise self.probe_error

    def fault(self, point):
        if point == self.fault_point:
            raise Crash(point)

    def tx(self, binding=None, fault=None):
        return MODULE.QualificationTransaction(
            self.state, self.config, self.units,
            self.binding if binding is None else binding,
            run=self.systemd, probe=self.probe,
            verify_installed=lambda: None, verify_config=lambda: None,
            fault=fault or self.fault,
        )

    def journal(self):
        return self.state / "qualification.json"

    def test_nested_unit_verification_can_take_its_transaction_lock(self):
        # The orchestrator already serializes both transactions using the
        # global installer lock. Qualification's private lock must not
        # self-deadlock the installed-unit verifier's independent local lock.
        import fcntl
        seen = []
        def verify_installed():
            fd = os.open(self.state / "lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                seen.append(True)
            finally:
                os.close(fd)
        tx = MODULE.QualificationTransaction(
            self.state, self.config, self.units, self.binding,
            run=self.systemd, probe=self.probe, verify_installed=verify_installed)
        self.assertEqual(tx.run_mode("fresh"), "qualified")
        self.assertEqual(tx.run_mode("verify"), "qualified")
        self.assertEqual(len(seen), 2)

    def test_fresh_verify_status_and_no_boot_enablement(self):
        self.assertEqual(self.tx().run_mode("status"), "none")
        self.assertEqual(self.tx().run_mode("fresh"), "qualified")
        self.assertEqual(self.tx().run_mode("status"), "qualified")
        self.assertEqual(self.tx().run_mode("verify"), "qualified")
        self.assertEqual(self.tx().run_mode("resume"), "qualified")
        self.assertEqual(self.systemd.states, {u: "active" for u in MODULE.UNITS})
        self.assertFalse(any(command[1] == "enable" for command in self.systemd.calls))
        doc = json.loads(self.journal().read_text())
        self.assertEqual(doc["phase"], "qualified")
        self.assertEqual(doc["started"], [])
        self.assertEqual(self.journal().stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.state.glob(".qualification-*")), [])
        with self.assertRaises(MODULE.QualificationError) as error:
            self.tx().run_mode("fresh")
        self.assertEqual(error.exception.code, 73)
        # External stop is detected by verification without mutating the journal.
        before = self.journal().read_bytes()
        self.systemd.states["cptr-mcp.service"] = "inactive"
        with self.assertRaises(MODULE.QualificationError) as error:
            self.tx().run_mode("verify")
        self.assertEqual(error.exception.code, 73)
        self.assertEqual(self.journal().read_bytes(), before)

    def test_preconditions_fail_without_journal(self):
        def fail_config():
            raise MODULE.QualificationError("bad config", 65)

        def fail_installed():
            raise MODULE.QualificationError("bad bundle", 65)

        cases = [
            ("load", 66,
             lambda: self.systemd.load.__setitem__("cptr-backend.service", "not-found"),
             lambda: self.systemd.load.__setitem__("cptr-backend.service", "loaded"), None),
            ("active", 73,
             lambda: self.systemd.states.__setitem__("cptr-mcp.service", "active"),
             lambda: self.systemd.states.__setitem__("cptr-mcp.service", "inactive"), None),
            ("user", 65,
             lambda: self.systemd.user.__setitem__("cptr-mcp.service", "nobody"),
             lambda: self.systemd.user.__setitem__("cptr-mcp.service", "cptr"), None),
            ("enabled", 73,
             lambda: self.systemd.enabled.__setitem__("cptr-backend.service", "enabled"),
             lambda: self.systemd.enabled.__setitem__("cptr-backend.service", "disabled"), None),
            ("config", 65, lambda: None, lambda: None, fail_config),
            ("installed", 65, lambda: None, lambda: None, fail_installed),
        ]
        for name, code, setup, cleanup, callback in cases:
            with self.subTest(name=name):
                setup()
                before = dict(self.systemd.states)
                try:
                    tx = MODULE.QualificationTransaction(
                        self.state, self.config, self.units, dict(BINDING),
                        run=self.systemd, probe=self.probe,
                        verify_installed=(callback if name == "installed" else (lambda: None)),
                        verify_config=(callback if name == "config" else (lambda: None)),
                    )
                    with self.assertRaises(MODULE.QualificationError) as error:
                        tx.run_mode("fresh")
                    self.assertEqual(error.exception.code, code)
                    self.assertFalse(self.journal().exists())
                    # Refusals must not start or stop any unit.
                    self.assertEqual(self.systemd.states, before)
                finally:
                    cleanup()

    def test_binding_mismatch_preserves_journal(self):
        self.tx().run_mode("fresh")
        before = self.journal().read_bytes()
        for key in sorted(BINDING):
            changed = dict(BINDING)
            if key == "release":
                changed[key] = "/opt/cptr/releases/other"
            elif key in ("node_digest", "uv_digest", "artifact_digest"):
                changed[key] = "d" * 64
            elif key == "node":
                changed[key] = "22.2.0"
            else:
                changed[key] = " ".join(["4" * 40, "5" * 40, "6" * 40])
            with self.subTest(key=key):
                with self.assertRaises(MODULE.QualificationError):
                    self.tx(binding=changed).run_mode("resume")
                self.assertEqual(self.journal().read_bytes(), before)

    def test_interrupt_every_boundary_and_resume(self):
        points = [
            "intent",
            "before-start:cptr-backend.service",
            "after-start:cptr-backend.service",
            "before-start:cptr-mcp.service",
            "after-start:cptr-mcp.service",
            "before-probe",
            "after-probe",
            "committed",
        ]
        for point in points:
            with self.subTest(point=point), tempfile.TemporaryDirectory() as tmp:
                state = Path(tmp) / "state"
                state.mkdir(mode=0o700)
                systemd = FakeSystemd()
                original_systemd = self.systemd
                original_state = self.state
                self.systemd = systemd
                self.state = state
                try:
                    def fault(at, point=point):
                        if at == point:
                            raise Crash(at)

                    with self.assertRaises(Crash):
                        self.tx(fault=fault).run_mode("fresh")
                    self.assertTrue(self.journal().exists())
                    doc = json.loads(self.journal().read_text())
                    if point == "committed":
                        self.assertEqual(doc["phase"], "qualified")
                        self.assertEqual(systemd.states, {u: "active" for u in MODULE.UNITS})
                    else:
                        # Caught faults are rolled back; only the cross-process
                        # SIGKILL test leaves active units behind for resume.
                        self.assertEqual(doc["phase"], "applying")
                        self.assertEqual(doc["started"], [])
                        self.assertEqual(systemd.states, {u: "inactive" for u in MODULE.UNITS})
                    self.assertEqual(self.tx().run_mode("resume"), "qualified")
                    self.assertEqual(self.tx().run_mode("verify"), "qualified")
                    self.assertEqual(systemd.states, {u: "active" for u in MODULE.UNITS})
                    self.assertFalse(any(c[1] == "enable" for c in systemd.calls))
                    starts = [c[2] for c in systemd.calls if c[1] == "start"]
                    if point == "committed":
                        self.assertEqual(starts.count("cptr-backend.service"), 1)
                        self.assertEqual(starts.count("cptr-mcp.service"), 1)
                    self.assertEqual(list(state.glob(".qualification-*")), [])
                finally:
                    self.systemd = original_systemd
                    self.state = original_state

    def test_probe_failure_rolls_back_then_resume_retries(self):
        self.probe_error = RuntimeError("probe failed")
        with self.assertRaises(RuntimeError):
            self.tx().run_mode("fresh")
        doc = json.loads(self.journal().read_text())
        self.assertEqual(doc["phase"], "applying")
        self.assertEqual(doc["started"], [])
        self.assertEqual(self.systemd.states, {u: "inactive" for u in MODULE.UNITS})
        stops = [c[2] for c in self.systemd.calls if c[1] == "stop"]
        self.assertEqual(stops, ["cptr-mcp.service", "cptr-backend.service"])
        self.probe_error = None
        self.assertEqual(self.tx().run_mode("resume"), "qualified")
        self.assertEqual(self.systemd.states, {u: "active" for u in MODULE.UNITS})

    def test_rollback_stop_failure_preserves_intent_for_resume(self):
        self.probe_error = RuntimeError("probe failed")
        self.systemd.fail_stop.add("cptr-backend.service")
        with self.assertRaises(MODULE.QualificationError) as error:
            self.tx().run_mode("fresh")
        self.assertEqual(error.exception.code, 73)
        doc = json.loads(self.journal().read_text())
        self.assertEqual(doc["phase"], "applying")
        self.assertEqual(doc["started"], ["cptr-backend.service"])
        self.systemd.fail_stop.clear()
        self.probe_error = None
        self.assertEqual(self.tx().run_mode("resume"), "qualified")
        self.assertEqual(self.systemd.states, {u: "active" for u in MODULE.UNITS})

    def test_unexpected_external_active_unit_refused(self):
        self.fault_point = "intent"
        with self.assertRaises(Crash):
            self.tx().run_mode("fresh")
        before = self.journal().read_bytes()
        self.systemd.states["cptr-mcp.service"] = "active"
        with self.assertRaises(MODULE.QualificationError) as error:
            self.tx().run_mode("resume")
        self.assertEqual(error.exception.code, 73)
        self.assertEqual(self.journal().read_bytes(), before)
        self.assertFalse(any(c[1] in ("start", "stop") for c in self.systemd.calls))

    def test_lock_contention(self):
        with self.tx().locked():
            with self.assertRaises(MODULE.QualificationError) as error:
                self.tx().run_mode("status")
            self.assertEqual(error.exception.code, 75)

    def test_transitional_systemd_states_fail_closed(self):
        transitional = ("activating", "deactivating", "reloading",
                        "refreshing", "maintenance")
        for state in transitional:
            with self.subTest(state=state):
                self.systemd.states["cptr-mcp.service"] = state
                self.systemd.calls.clear()
                try:
                    with self.assertRaises(MODULE.QualificationError) as error:
                        self.tx().run_mode("fresh")
                    self.assertEqual(error.exception.code, 73)
                    self.assertFalse(self.journal().exists())
                    self.assertEqual(self.systemd.states["cptr-mcp.service"], state)
                    self.assertFalse(any(
                        call[1] in ("start", "stop") for call in self.systemd.calls))
                finally:
                    self.systemd.states["cptr-mcp.service"] = "inactive"
        # A recorded resume must also refuse a transitional unit without
        # clearing the journal or touching any service.
        self.fault_point = "intent"
        with self.assertRaises(Crash):
            self.tx().run_mode("fresh")
        self.fault_point = None
        before = self.journal().read_bytes()
        self.systemd.calls.clear()
        self.systemd.states["cptr-backend.service"] = "activating"
        try:
            with self.assertRaises(MODULE.QualificationError) as error:
                self.tx().run_mode("resume")
            self.assertEqual(error.exception.code, 73)
            self.assertEqual(self.journal().read_bytes(), before)
            self.assertFalse(any(
                call[1] in ("start", "stop") for call in self.systemd.calls))
        finally:
            self.systemd.states["cptr-backend.service"] = "inactive"

    def test_default_run_is_bounded(self):
        with patch.object(MODULE.subprocess, "run") as fake_run:
            fake_run.return_value = subprocess.CompletedProcess(
                ["systemctl"], 0, "active\n", "")
            self.assertEqual(MODULE.default_run(["systemctl"]), "active")
            self.assertIsNotNone(fake_run.call_args.kwargs.get("timeout"))
            self.assertGreater(fake_run.call_args.kwargs["timeout"], 0)
        with self.assertRaises(subprocess.TimeoutExpired):
            MODULE.default_run(
                [sys.executable, "-I", "-c", "import time; time.sleep(5)"],
                timeout=0.2,
            )
        with patch.object(MODULE.subprocess, "run") as fake_run:
            fake_run.return_value = subprocess.CompletedProcess(
                ["systemctl"], 0, "x" * (MODULE.LIMIT + 1), "")
            with self.assertRaisesRegex(MODULE.QualificationError, "exceeded"):
                MODULE.default_run(["systemctl"])

    def test_commit_save_failure_stops_units_and_keeps_applying(self):
        tx = self.tx()
        original_save = tx.save
        failed = []

        def save(doc):
            if doc.get("phase") == "qualified" and not failed:
                failed.append(dict(doc))
                raise OSError("injected commit save failure")
            return original_save(doc)

        tx.save = save
        with self.assertRaisesRegex(OSError, "commit save failure"):
            tx.run_mode("fresh")
        self.assertTrue(failed)
        doc = json.loads(self.journal().read_text())
        self.assertEqual(doc["phase"], "applying")
        self.assertEqual(doc["started"], [])
        self.assertEqual(self.systemd.states, {u: "inactive" for u in MODULE.UNITS})
        stops = [call[2] for call in self.systemd.calls if call[1] == "stop"]
        self.assertEqual(stops, ["cptr-mcp.service", "cptr-backend.service"])
        self.assertEqual(list(self.state.glob(".qualification-*")), [])
        self.assertEqual(self.tx().run_mode("resume"), "qualified")
        self.assertEqual(self.systemd.states, {u: "active" for u in MODULE.UNITS})

    def test_verify_requires_commit_and_missing_resume(self):
        with self.assertRaises(MODULE.QualificationError) as error:
            self.tx().run_mode("resume")
        self.assertEqual(error.exception.code, 66)
        self.fault_point = "intent"
        with self.assertRaises(Crash):
            self.tx().run_mode("fresh")
        self.fault_point = None
        with self.assertRaises(MODULE.QualificationError) as error:
            self.tx().run_mode("verify")
        self.assertEqual(error.exception.code, 66)
        self.assertEqual(self.tx().run_mode("status"), "applying")

    def test_cross_process_sigkill_after_start_and_resume(self):
        state_file = self.state / "systemd-state.json"
        state_file.write_text(json.dumps({u: "inactive" for u in MODULE.UNITS}))
        code = """
import json, os, pathlib, runpy, sys
m = runpy.run_path(sys.argv[1])
state = pathlib.Path(sys.argv[2])
state_file = pathlib.Path(sys.argv[3])
binding = json.loads(sys.argv[4])
def load():
    return json.loads(state_file.read_text())
def save(value):
    tmp = state_file.with_name(state_file.name + '.tmp')
    tmp.write_text(json.dumps(value))
    os.replace(tmp, state_file)
def run(command):
    if command[0] != 'systemctl':
        raise AssertionError(command)
    if command[1] == 'show':
        prop, unit = command[3], command[5]
        if prop == 'LoadState': return 'loaded'
        if prop == 'ActiveState': return load()[unit]
        if prop == 'User': return 'cptr'
        if prop == 'UnitFileState': return 'disabled'
        raise AssertionError(prop)
    if command[1] == 'start':
        values = load(); values[command[2]] = 'active'; save(values)
        print('ready', flush=True)
        sys.stdin.read()
    if command[1] == 'stop':
        values = load(); values[command[2]] = 'inactive'; save(values)
    return ''
def fault(point):
    pass
tx = m['QualificationTransaction'](state, state.parent / 'config', state.parent / 'units', binding,
                                   run=run, probe=lambda: None, verify_installed=lambda: None,
                                   verify_config=lambda: None, fault=fault)
print(tx.run_mode('fresh'))
"""
        state_dir = self.state
        config = self.root / "config"
        units = self.root / "units"
        child = subprocess.Popen(
            [sys.executable, "-I", "-c", code,
             str(ONECLICK / "local-qualification-transaction.py"),
             str(state_dir), str(state_file), json.dumps(BINDING)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        try:
            self.assertTrue(select.select([child.stdout], [], [], 10)[0])
            self.assertEqual(child.stdout.readline().strip(), "ready")
            child.kill()
            child.wait(timeout=10)
            self.assertEqual(child.returncode, -9)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)
            if child.stdin is not None:
                child.stdin.close()
            if child.stdout is not None:
                child.stdout.close()
        doc = json.loads(self.journal().read_text())
        self.assertEqual(doc["phase"], "applying")
        self.assertEqual(doc["started"], ["cptr-backend.service"])
        self.assertEqual(json.loads(state_file.read_text())["cptr-backend.service"], "active")
        observed = json.loads(state_file.read_text())

        def file_run(command):
            if command[0] != "systemctl":
                raise AssertionError(command)
            if command[1] == "show":
                prop, unit = command[3], command[5]
                return {"LoadState": "loaded", "ActiveState": observed[unit],
                        "User": "cptr", "UnitFileState": "disabled"}[prop]
            if command[1] == "start":
                observed[command[2]] = "active"
                return ""
            if command[1] == "stop":
                observed[command[2]] = "inactive"
                return ""
            raise AssertionError(command)

        resumed = MODULE.QualificationTransaction(
            state_dir, config, units, dict(BINDING), run=file_run, probe=lambda: None,
            verify_installed=lambda: None, verify_config=lambda: None,
        )
        self.assertEqual(resumed.run_mode("resume"), "qualified")
        self.assertEqual(observed, {u: "active" for u in MODULE.UNITS})
        self.assertEqual(resumed.run_mode("verify"), "qualified")


if __name__ == "__main__":
    unittest.main()
