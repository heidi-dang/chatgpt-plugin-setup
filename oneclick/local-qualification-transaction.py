#!/usr/bin/env python3
"""Durable, resumable local backend/MCP qualification transaction.

Qualification is deliberate and explicit: it starts only the preinstalled
backend and MCP units, verifies local authenticated discovery, never enables
boot activation, and never configures or starts a tunnel, browser extension
or public plugin/OAuth surface.
"""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import uuid

UNITS = ("cptr-backend.service", "cptr-mcp.service")
BINDING_KEYS = {"release", "node", "node_digest", "uv_digest", "release_tuple", "artifact_digest"}
LIMIT = 65536
COMMAND_TIMEOUT = 60
# systemd ActiveState values: only active is fully live; only inactive/failed
# are quiescent. Transitional states must never be treated as inactive.
ACTIVE_STATE = "active"
INACTIVE_STATES = frozenset({"inactive", "failed"})
KNOWN_STATES = frozenset({
    "active", "reloading", "refreshing", "inactive", "failed",
    "activating", "deactivating", "maintenance",
})


class QualificationError(RuntimeError):
    def __init__(self, message, code=65):
        super().__init__(message)
        self.code = code


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def validate_binding(binding):
    if not isinstance(binding, dict) or set(binding) != BINDING_KEYS:
        raise QualificationError("Invalid qualification manifest binding")
    checks = (
        ("release", r"/opt/cptr/releases/[A-Za-z0-9_-]+"),
        ("node", r"22\.[0-9]+\.[0-9]+"),
        ("node_digest", r"[a-f0-9]{64}"),
        ("uv_digest", r"[a-f0-9]{64}"),
        ("release_tuple", r"[a-f0-9]{40}( [a-f0-9]{40}){2}"),
        ("artifact_digest", r"[a-f0-9]{64}"),
    )
    for key, pattern in checks:
        if not isinstance(binding[key], str) or not re.fullmatch(pattern, binding[key]):
            raise QualificationError(f"Invalid qualification field: {key}")
    return dict(binding)


def default_run(command, timeout=None):
    effective = COMMAND_TIMEOUT if timeout is None else timeout
    if (not isinstance(effective, (int, float)) or isinstance(effective, bool)
            or effective <= 0):
        raise QualificationError("Invalid command timeout", 65)
    result = subprocess.run(command, check=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, timeout=effective)
    if len(result.stdout) > LIMIT or len(result.stderr) > LIMIT:
        raise QualificationError("System command output exceeded limit", 65)
    return result.stdout.strip()


class QualificationTransaction:
    """Single-host qualification decision journal under an exclusive lock."""

    def __init__(self, state, config, units_dir, binding, run=default_run,
                 probe=None, verify_installed=None, verify_config=None,
                 fault=lambda point: None, uid=None):
        self.state = Path(state)
        self.config = Path(config)
        self.units_dir = Path(units_dir)
        self.binding = validate_binding(binding)
        self.uid = os.geteuid() if uid is None else uid
        info = self.state.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != self.uid
                or stat.S_IMODE(info.st_mode) != 0o700):
            raise QualificationError("Untrusted qualification state")
        self.binding_inode = (info.st_dev, info.st_ino)
        self.path = self.state / "qualification.json"
        # The global installer lock serializes orchestration with the unit
        # transaction. Use a distinct local journal lock: the installed-unit
        # verifier must acquire its own "lock" while qualification is active.
        self.lock_path = self.state / "qualification.lock"
        self.run = run
        self.probe = probe or (lambda: None)
        self.verify_installed = verify_installed or (lambda: None)
        self.verify_config = verify_config or (lambda: None)
        self.fault = fault

    def check_state(self):
        info = self.state.lstat()
        if ((info.st_dev, info.st_ino) != self.binding_inode
                or not stat.S_ISDIR(info.st_mode) or info.st_uid != self.uid
                or stat.S_IMODE(info.st_mode) != 0o700):
            raise QualificationError("Qualification state changed")

    def check_file(self, fd, exact_mode=0o600):
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.uid
                or stat.S_IMODE(info.st_mode) != exact_mode or info.st_nlink != 1):
            raise QualificationError("Untrusted qualification file")

    @contextlib.contextmanager
    def locked(self):
        self.check_state()
        fd = os.open(self.lock_path,
                     os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            self.check_file(fd)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise QualificationError("Another qualification operation is active", 75) from error
            self.check_state()
            sync_dir(self.state)
            yield
        finally:
            os.close(fd)

    def read(self):
        self.check_state()
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        try:
            self.check_file(fd)
            with os.fdopen(os.dup(fd), "rb") as stream:
                raw = stream.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise QualificationError("Oversized qualification journal")
            doc = json.loads(raw)
        except (ValueError, json.JSONDecodeError) as error:
            if isinstance(error, QualificationError):
                raise
            raise QualificationError("Invalid qualification journal JSON") from error
        finally:
            os.close(fd)
        if not isinstance(doc, dict) or set(doc) != {"version", "id", "binding", "phase", "started"}:
            raise QualificationError("Invalid qualification journal")
        if (type(doc["version"]) is not int or doc["version"] != 1
                or not isinstance(doc["id"], str) or not re.fullmatch(r"[a-f0-9]{32}", doc["id"])
                or doc["binding"] != self.binding
                or doc["phase"] not in ("applying", "qualified")):
            raise QualificationError("Invalid qualification journal binding or phase")
        started = doc["started"]
        if (not isinstance(started, list) or any(not isinstance(unit, str) for unit in started)
                or len(set(started)) != len(started) or any(unit not in UNITS for unit in started)):
            raise QualificationError("Invalid qualification unit list")
        if doc["phase"] == "qualified" and started:
            raise QualificationError("Qualified journal has unfinished units")
        return doc

    def save(self, doc):
        self.check_state()
        tmp = self.state / (".qualification-" + uuid.uuid4().hex)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        owned = os.fstat(fd)
        try:
            try:
                data = memoryview(json.dumps(doc, sort_keys=True).encode())
                while data:
                    written = os.write(fd, data)
                    if written <= 0:
                        raise OSError("Zero qualification journal write")
                    data = data[written:]
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp, self.path)
            sync_dir(self.state)
        except BaseException:
            if os.path.lexists(tmp):
                info = tmp.lstat()
                if ((info.st_dev, info.st_ino) == (owned.st_dev, owned.st_ino)
                        and info.st_nlink == 1):
                    tmp.unlink()
                    sync_dir(self.state)
            raise

    def _unit_state(self, unit):
        state = self.run(["systemctl", "show", "-p", "ActiveState", "--value", unit])
        if not isinstance(state, str) or state not in KNOWN_STATES:
            raise QualificationError(
                f"Unit {unit} has unexpected ActiveState: {state}", 73)
        return state

    def _unit_active(self, unit):
        return self._unit_state(unit) == ACTIVE_STATE

    def _check_units_static(self):
        for unit in UNITS:
            load_state = self.run(["systemctl", "show", "-p", "LoadState", "--value", unit])
            if load_state != "loaded":
                raise QualificationError(f"Unit {unit} is not loaded (state={load_state})", 66)
            service_user = self.run(["systemctl", "show", "-p", "User", "--value", unit])
            if service_user != "cptr":
                raise QualificationError(f"Unit {unit} has unexpected service user", 65)
            enabled = self.run(["systemctl", "show", "-p", "UnitFileState", "--value", unit])
            if enabled in ("enabled", "enabled-runtime"):
                raise QualificationError(f"Unit {unit} is enabled for boot; refusing", 73)

    def _precondition_inactive(self):
        self._check_units_static()
        for unit in UNITS:
            state = self._unit_state(unit)
            if state not in INACTIVE_STATES:
                raise QualificationError(
                    f"Unit {unit} is not inactive (state={state})", 73)
        self.verify_config()
        self.verify_installed()

    def _verify_live(self):
        self._check_units_static()
        self.verify_config()
        self.verify_installed()
        for unit in UNITS:
            state = self._unit_state(unit)
            if state != ACTIVE_STATE:
                raise QualificationError(
                    f"Unit {unit} is not active (state={state})", 73)
        self.probe()

    def _stop_started(self, doc):
        remaining = list(doc["started"])
        error = None
        for unit in reversed(list(remaining)):
            try:
                self.run(["systemctl", "stop", unit])
            except Exception as exc:  # Preserve the failed unit for a later resume.
                error = exc
                continue
            remaining.remove(unit)
        doc["started"] = [unit for unit in doc["started"] if unit in remaining]
        self.save(doc)
        if error is not None:
            raise QualificationError("Qualification rollback could not stop every unit", 73) from error

    def _apply(self, doc):
        # A process may die after one or both units started. Only units recorded
        # in our intent journal are ours; unexpected active or transitional
        # units fail closed rather than being mistaken for inactive services.
        states = {unit: self._unit_state(unit) for unit in UNITS}
        if any(state not in (ACTIVE_STATE, "inactive", "failed")
               for state in states.values()):
            raise QualificationError(
                "Qualification unit is in a transitional state", 73)
        active = {unit: states[unit] == ACTIVE_STATE for unit in UNITS}
        recorded = set(doc["started"])
        if any(active[unit] and unit not in recorded for unit in UNITS):
            raise QualificationError("Unexpected active qualification unit", 73)
        if recorded and not (recorded == set(UNITS) and all(active.values())):
            self._stop_started(doc)
        try:
            for unit in UNITS:
                if self._unit_state(unit) != ACTIVE_STATE:
                    if unit not in doc["started"]:
                        doc["started"].append(unit)
                        self.save(doc)
                    self.fault("before-start:" + unit)
                    self.run(["systemctl", "start", unit])
                    self.fault("after-start:" + unit)
            self.fault("before-probe")
            for unit in UNITS:
                state = self._unit_state(unit)
                if state != ACTIVE_STATE:
                    raise QualificationError(
                        f"Unit {unit} failed to become active (state={state})", 78)
            self.probe()
            self.fault("after-probe")
            for unit in UNITS:
                state = self._unit_state(unit)
                if state != ACTIVE_STATE:
                    raise QualificationError(
                        f"Unit {unit} stopped before qualification commit (state={state})", 78)
            # Publish the terminal decision without clearing the durable service
            # intent until the commit is safely on disk. If save fails, the
            # except path must still stop every unit recorded in doc["started"].
            committed = dict(doc)
            committed["phase"] = "qualified"
            committed["started"] = []
            self.save(committed)
            doc["phase"] = "qualified"
            doc["started"] = []
            self.fault("committed")
        except BaseException:
            try:
                self._stop_started(doc)
            except QualificationError as rollback_error:
                raise QualificationError(
                    f"{rollback_error}; original qualification failure retained", rollback_error.code
                ) from rollback_error
            raise

    def run_mode(self, mode):
        if mode not in ("fresh", "resume", "status", "verify"):
            raise QualificationError("Invalid qualification mode", 64)
        with self.locked():
            doc = self.read()
            if mode == "status":
                return "none" if doc is None else doc["phase"]
            if mode == "fresh":
                if doc is not None:
                    raise QualificationError("Existing qualification transaction; resume explicitly", 73)
                self._precondition_inactive()
                doc = {"version": 1, "id": uuid.uuid4().hex, "binding": self.binding,
                       "phase": "applying", "started": []}
                self.save(doc)
                self.fault("intent")
            elif doc is None:
                raise QualificationError("Missing qualification transaction", 66)
            if mode == "verify" and doc["phase"] != "qualified":
                raise QualificationError("Qualification not committed", 66)
            if doc["phase"] == "qualified":
                if mode in ("verify", "resume"):
                    self._verify_live()
                return "qualified"
            if mode == "resume":
                self._check_units_static()
                self.verify_config()
                self.verify_installed()
            self._apply(doc)
            return "qualified"


if __name__ == "__main__":
    # The privileged entry point is the development orchestrator, which passes
    # a validated manifest binding and holds the global installer lock.
    print("Use development-orchestrator.py qualify MODE RELEASE NODE NODE_SHA256 UV_SHA256.",
          file=sys.stderr)
    raise SystemExit(64)
