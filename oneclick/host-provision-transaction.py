#!/usr/bin/env python3
"""Crash-resumable, ownership-checked provisioning of the CPTR host skeleton."""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import uuid


JOURNAL = "var/lib/.cptr-oneclick-provision.json"
LOCK = "var/lib/.cptr-oneclick-provision.lock"
SERVICE_ACCOUNT = "cptr"
SERVICE_HOME = "/var/lib/cptr"
SERVICE_SHELL = "/usr/sbin/nologin"
TRANSACTION_ID = re.compile(r"^[a-f0-9]{32}$")
OWNERSHIP_MARKER = ".cptr-oneclick-owner"


class ProvisionError(Exception):
    def __init__(self, message: str, code: int = 65):
        super().__init__(message)
        self.code = code


class SystemAccounts:
    """The small account interface used by the transaction and its fixtures."""

    @staticmethod
    def _getent(database: str, key: str | None = None) -> str | None:
        command = ["getent", database]
        if key is not None:
            command.append(str(key))
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode == 2:
            return None
        if result.returncode:
            raise ProvisionError(f"getent {database} failed with exit {result.returncode}")
        return result.stdout.rstrip("\n")

    def group(self, name: str) -> dict | None:
        value = self._getent("group", name)
        if value is None:
            return None
        fields = value.split(":")
        if len(fields) != 4:
            raise ProvisionError("Invalid group database entry")
        return {"name": fields[0], "gid": int(fields[2]), "members": fields[3].split(",") if fields[3] else []}

    def group_by_gid(self, gid: int) -> dict | None:
        value = self._getent("group", gid)
        if value is None:
            return None
        fields = value.split(":")
        if len(fields) != 4:
            raise ProvisionError("Invalid group database entry")
        return {"name": fields[0], "gid": int(fields[2]), "members": fields[3].split(",") if fields[3] else []}

    def gshadow(self, name: str) -> dict | None:
        value = self._getent("gshadow", name)
        if value is None:
            return None
        fields = value.split(":")
        if len(fields) != 4:
            raise ProvisionError("Invalid gshadow database entry")
        return {
            "name": fields[0],
            "locked": fields[1].startswith(("!", "*")),
            "admins": fields[2].split(",") if fields[2] else [],
            "members": fields[3].split(",") if fields[3] else [],
        }

    def user(self, name: str) -> dict | None:
        value = self._getent("passwd", name)
        if value is None:
            return None
        fields = value.split(":")
        if len(fields) != 7:
            raise ProvisionError("Invalid passwd database entry")
        shadow = self._getent("shadow", name)
        locked = False
        if shadow is not None:
            shadow_fields = shadow.split(":")
            locked = len(shadow_fields) >= 2 and shadow_fields[1].startswith(("!", "*"))
        return {
            "name": fields[0],
            "uid": int(fields[2]),
            "gid": int(fields[3]),
            "home": fields[5],
            "shell": fields[6],
            "locked": locked,
        }

    def user_by_uid(self, uid: int) -> dict | None:
        value = self._getent("passwd", uid)
        if value is None:
            return None
        fields = value.split(":")
        if len(fields) != 7:
            raise ProvisionError("Invalid passwd database entry")
        return self.user(fields[0])

    def all_gids(self) -> set[int]:
        value = self._getent("group")
        return {int(row.split(":")[2]) for row in value.splitlines() if len(row.split(":")) == 4} if value else set()

    def all_uids(self) -> set[int]:
        value = self._getent("passwd")
        return {int(row.split(":")[2]) for row in value.splitlines() if len(row.split(":")) == 7} if value else set()

    @staticmethod
    def add_group(name: str, gid: int) -> None:
        _run_account_command(["groupadd", "--system", "--gid", str(gid), name])

    @staticmethod
    def add_user(name: str, uid: int, gid: int, home: str, shell: str) -> None:
        _run_account_command([
            "useradd", "--system", "--uid", str(uid), "--gid", str(gid),
            "--home-dir", home, "--no-create-home", "--shell", shell,
            "--password", "!", name,
        ])


def _run_account_command(command: list[str]) -> None:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise ProvisionError(f"{Path(command[0]).name} failed with exit {result.returncode}", result.returncode)


def _login_id_bounds(path: Path, minimum: str, maximum: str) -> tuple[int, int]:
    values: dict[str, int] = {}
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise ProvisionError("System account ID configuration is not a regular file")
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise ProvisionError("System account ID configuration is not root-controlled")
        for line in path.read_text().splitlines():
            fields = line.split("#", 1)[0].split()
            if len(fields) == 2 and fields[0] in (minimum, maximum):
                values[fields[0]] = int(fields[1])
    except OSError as error:
        raise ProvisionError("Cannot read system account ID ranges") from error
    low = values.get(minimum, 100)
    high = values.get(maximum, 999)
    if low < 1 or high < low or high > 2**31 - 1:
        raise ProvisionError("Invalid system account ID range")
    return low, high


def _choose_id(used: set[int], bounds: tuple[int, int], label: str) -> int:
    for candidate in range(bounds[0], bounds[1] + 1):
        if candidate not in used:
            return candidate
    raise ProvisionError(f"No free system {label} ID")


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _identity(info: os.stat_result) -> dict[str, int]:
    return {
        "dev": int(info.st_dev),
        "ino": int(info.st_ino),
        "uid": int(info.st_uid),
        "gid": int(info.st_gid),
        "mode": int(stat.S_IMODE(info.st_mode)),
    }


def _identity_shape(value: object) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"dev", "ino", "uid", "gid", "mode"}
        and all(type(item) is int and item >= 0 for item in value.values())
        and value["ino"] > 0
    )


def _rename_noreplace(source: Path, target: Path) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise ProvisionError("renameat2 is required for atomic no-replace publication")
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    result = renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1)
    if result:
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            raise ProvisionError(f"Provisioning target already exists: {target}", 73)
        raise OSError(code, os.strerror(code), str(target))


def _sync_account_databases(etc: Path, root_uid: int) -> None:
    for name in ("passwd", "group", "shadow", "gshadow"):
        path = etc / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_uid != root_uid or info.st_mode & 0o022:
            raise ProvisionError(f"Untrusted account database file: {path}")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    _sync_directory(etc)


class HostProvisioner:
    """Durably create or explicitly resume the fresh-host account and directories."""

    PHASES = {
        "planned", "group-intent", "group-ready", "user-intent",
        "user-ready", "directories", "committed",
    }
    TRANSITIONS = {
        "planned": "group-intent",
        "group-intent": "group-ready",
        "group-ready": "user-intent",
        "user-intent": "user-ready",
        "user-ready": "directories",
        "directories": "committed",
    }

    def __init__(
        self,
        base: str | Path = "/",
        *,
        accounts=None,
        root_uid: int = 0,
        root_gid: int = 0,
        uid_range: tuple[int, int] | None = None,
        gid_range: tuple[int, int] | None = None,
        fault=None,
    ):
        self.base = Path(os.path.abspath(base))
        self.root_uid = root_uid
        self.root_gid = root_gid
        self.accounts = accounts or SystemAccounts()
        self.uid_range = uid_range
        self.gid_range = gid_range
        self.fault = fault or (lambda _point: None)
        self.journal_path = self.base / JOURNAL
        self.lock_path = self.base / LOCK
        self.document: dict | None = None

    def _path(self, relative: str) -> Path:
        candidate = self.base / relative
        if not candidate.is_relative_to(self.base):
            raise ProvisionError("Journal path escapes the configured root")
        return candidate

    def _trusted_directory(self, directory: Path) -> None:
        try:
            relative = directory.relative_to(self.base)
        except ValueError as error:
            raise ProvisionError(f"Path escapes configured root: {directory}") from error
        current = self.base
        chain = [current]
        for part in relative.parts:
            current = current / part
            chain.append(current)
        for path in chain:
            info = path.lstat()
            if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                    or info.st_uid != self.root_uid or info.st_mode & 0o022):
                raise ProvisionError(f"Untrusted directory: {path}")

    def _directory_specs(self, uid: int, gid: int, transaction: str) -> list[dict]:
        rows = [
            ("etc/cptr", self.root_uid, gid, 0o750),
            ("opt/cptr", self.root_uid, self.root_gid, 0o755),
            ("opt/cptr/releases", self.root_uid, self.root_gid, 0o755),
            ("var/lib/cptr", self.root_uid, gid, 0o750),
            ("var/lib/cptr/data", uid, gid, 0o700),
            ("var/lib/cptr/mcp", uid, gid, 0o700),
            ("var/lib/cptr-oneclick", self.root_uid, self.root_gid, 0o700),
        ]
        result = []
        for index, (target, owner, group, mode) in enumerate(rows):
            target_path = self._path(target)
            stage = str(target_path.parent.relative_to(self.base) / (
                f".{target_path.name}.cptr-oneclick-{transaction}-{index}.stage"
            ))
            result.append({
                "target": target,
                "staging": stage,
                "uid": owner,
                "gid": group,
                "mode": mode,
                "state": "pending",
                "stage_identity": None,
                "identity": None,
            })
        return result

    def _new_document(self) -> dict:
        self._trusted_directory(self._path("etc"))
        self._trusted_directory(self._path("opt"))
        for relative in (
            "etc/cptr", "opt/cptr", "opt/cptr/releases", "var/lib/cptr",
            "var/lib/cptr/data", "var/lib/cptr/mcp", "var/lib/cptr-oneclick",
            "var/lib/cptr-oneclick/lock",
        ):
            path = self._path(relative)
            if os.path.lexists(path):
                raise ProvisionError(f"Existing CPTR resource; refusing fresh provision: {path}", 73)
        if self.accounts.group(SERVICE_ACCOUNT) is not None:
            raise ProvisionError("Existing CPTR group; refusing fresh provision", 73)
        if self.accounts.user(SERVICE_ACCOUNT) is not None:
            raise ProvisionError("Existing CPTR account; refusing fresh provision", 73)
        uid_bounds = self.uid_range or _login_id_bounds(self._path("etc/login.defs"), "SYS_UID_MIN", "SYS_UID_MAX")
        gid_bounds = self.gid_range or _login_id_bounds(self._path("etc/login.defs"), "SYS_GID_MIN", "SYS_GID_MAX")
        uid = _choose_id(self.accounts.all_uids(), uid_bounds, "UID")
        gid = _choose_id(self.accounts.all_gids(), gid_bounds, "GID")
        transaction = uuid.uuid4().hex
        return {
            "version": 1,
            "root": str(self.base),
            "transaction": transaction,
            "phase": "planned",
            "uid": uid,
            "gid": gid,
            "group": {"name": SERVICE_ACCOUNT, "gid": gid, "state": "pending"},
            "user": {
                "name": SERVICE_ACCOUNT, "uid": uid, "gid": gid,
                "home": SERVICE_HOME, "shell": SERVICE_SHELL,
                "state": "pending",
            },
            "directories": self._directory_specs(uid, gid, transaction),
            "state_lock": {
                "target": "var/lib/cptr-oneclick/lock",
                "staging": f"var/lib/cptr-oneclick/.lock.cptr-oneclick-{transaction}.stage",
                "uid": self.root_uid,
                "gid": self.root_gid,
                "mode": 0o600,
                "state": "pending",
                "stage_identity": None,
                "identity": None,
            },
        }

    def _validate_document(self, document: object) -> dict:
        if not isinstance(document, dict) or set(document) != {
            "version", "root", "transaction", "phase", "uid", "gid",
            "group", "user", "directories", "state_lock",
        }:
            raise ProvisionError("Invalid host provisioning journal shape")
        if (type(document["version"]) is not int or document["version"] != 1
                or document["root"] != str(self.base)
                or not isinstance(document["transaction"], str)
                or not TRANSACTION_ID.fullmatch(document["transaction"])
                or not isinstance(document["phase"], str)
                or document["phase"] not in self.PHASES
                or type(document["uid"]) is not int or document["uid"] < 1
                or type(document["gid"]) is not int or document["gid"] < 1):
            raise ProvisionError("Invalid host provisioning journal header")
        uid, gid = document["uid"], document["gid"]
        expected_group = {"name": SERVICE_ACCOUNT, "gid": gid}
        group = document["group"]
        if (not isinstance(group, dict) or set(group) != {"name", "gid", "state"}
                or group["name"] != expected_group["name"] or group["gid"] != gid
                or not isinstance(group["state"], str)
                or group["state"] not in {"pending", "intent", "complete"}):
            raise ProvisionError("Invalid group record in host journal")
        expected_user = {
            "name": SERVICE_ACCOUNT, "uid": uid, "gid": gid,
            "home": SERVICE_HOME, "shell": SERVICE_SHELL,
        }
        user = document["user"]
        if (not isinstance(user, dict) or set(user) != { *expected_user.keys(), "state" }
                or any(user.get(key) != value for key, value in expected_user.items())
                or not isinstance(user["state"], str)
                or user["state"] not in {"pending", "intent", "complete"}):
            raise ProvisionError("Invalid user record in host journal")
        expected_dirs = self._directory_specs(uid, gid, document["transaction"])
        directories = document["directories"]
        if not isinstance(directories, list) or len(directories) != len(expected_dirs):
            raise ProvisionError("Invalid directory list in host journal")
        for actual, expected in zip(directories, expected_dirs):
            if not isinstance(actual, dict) or set(actual) != set(expected):
                raise ProvisionError("Invalid directory entry in host journal")
            for key in ("target", "staging", "uid", "gid", "mode"):
                if actual[key] != expected[key]:
                    raise ProvisionError("Unexpected directory target in host journal")
            if (not isinstance(actual["state"], str)
                    or actual["state"] not in {"pending", "staging", "ready", "published"}):
                raise ProvisionError("Invalid directory phase in host journal")
            for key in ("stage_identity", "identity"):
                value = actual[key]
                if value is not None and not _identity_shape(value):
                    raise ProvisionError("Invalid directory identity in host journal")
        state_lock = document["state_lock"]
        expected_lock = self._new_state_lock(uid, gid, document["transaction"])
        if not isinstance(state_lock, dict) or set(state_lock) != set(expected_lock):
            raise ProvisionError("Invalid lock entry in host journal")
        for key in ("target", "staging", "uid", "gid", "mode"):
            if state_lock[key] != expected_lock[key]:
                raise ProvisionError("Unexpected lock target in host journal")
        if (not isinstance(state_lock["state"], str)
                or state_lock["state"] not in {"pending", "staging", "ready", "published"}):
            raise ProvisionError("Invalid lock phase in host journal")
        for key in ("stage_identity", "identity"):
            value = state_lock[key]
            if value is not None and not _identity_shape(value):
                raise ProvisionError("Invalid lock identity in host journal")
        phase_account_states = {
            "planned": ("pending", "pending"),
            "group-intent": ("intent", "pending"),
            "group-ready": ("complete", "pending"),
            "user-intent": ("complete", "intent"),
            "user-ready": ("complete", "complete"),
            "directories": ("complete", "complete"),
            "committed": ("complete", "complete"),
        }
        if (group["state"], user["state"]) != phase_account_states[document["phase"]]:
            raise ProvisionError("Host journal phase does not match account records")
        directory_states = [item["state"] for item in directories]
        if document["phase"] in {"planned", "group-intent", "group-ready", "user-intent", "user-ready"}:
            if any(state != "pending" for state in directory_states) or state_lock["state"] != "pending":
                raise ProvisionError("Host journal has resources ahead of its account phase")
        elif document["phase"] == "committed":
            if any(state != "published" for state in directory_states) or state_lock["state"] != "published":
                raise ProvisionError("Committed host journal has incomplete resources")
        else:
            rank = {"published": 0, "staging": 1, "ready": 1, "pending": 2}
            if [rank[state] for state in directory_states] != sorted(rank[state] for state in directory_states):
                raise ProvisionError("Host journal directory sequence is inconsistent")
            if state_lock["state"] != "pending" and any(
                state != "published" for state in directory_states
            ):
                raise ProvisionError("Host state lock is ahead of directory publication")
        return document

    def _new_state_lock(self, uid: int, gid: int, transaction: str) -> dict:
        return {
            "target": "var/lib/cptr-oneclick/lock",
            "staging": f"var/lib/cptr-oneclick/.lock.cptr-oneclick-{transaction}.stage",
            "uid": self.root_uid,
            "gid": self.root_gid,
            "mode": 0o600,
            "state": "pending",
            "stage_identity": None,
            "identity": None,
        }

    def _read_journal(self) -> dict | None:
        if not os.path.lexists(self.journal_path):
            return None
        fd = os.open(self.journal_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.root_uid
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                raise ProvisionError("Untrusted host provisioning journal")
            data = bytearray()
            while True:
                block = os.read(fd, 65536)
                if not block:
                    break
                data.extend(block)
                if len(data) > 1024 * 1024:
                    raise ProvisionError("Host provisioning journal is too large")
        finally:
            os.close(fd)
        try:
            return self._validate_document(json.loads(data))
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ProvisionError("Malformed host provisioning journal") from error

    def _save(self) -> None:
        assert self.document is not None
        self._validate_document(self.document)
        parent = self.journal_path.parent
        self._trusted_directory(parent)
        payload = (json.dumps(self.document, sort_keys=True, separators=(",", ":")) + "\n").encode()
        temporary = parent / f".cptr-oneclick-provision-{self.document['transaction']}-{uuid.uuid4().hex}.tmp"
        fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
        try:
            os.fchmod(fd, 0o600)
            view = memoryview(payload)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        if os.path.lexists(self.journal_path):
            current = self._read_journal()
            if current is None or current["transaction"] != self.document["transaction"]:
                raise ProvisionError("Refusing to replace a foreign provisioning journal")
            os.replace(temporary, self.journal_path)
        else:
            try:
                _rename_noreplace(temporary, self.journal_path)
            except FileExistsError as error:
                raise ProvisionError("Provisioning journal appeared concurrently", 75) from error
        _sync_directory(parent)

    def _transition(self, phase: str) -> None:
        assert self.document is not None
        current = self.document["phase"]
        if self.TRANSITIONS.get(current) != phase:
            raise ProvisionError(f"Invalid transaction phase transition: {current} -> {phase}")
        self.document["phase"] = phase
        self._save()

    @contextlib.contextmanager
    def _transaction_lock(self):
        self._trusted_directory(self.lock_path.parent)
        fd = os.open(
            self.lock_path,
            os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
        )
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.root_uid
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                    or info.st_size != 0):
                raise ProvisionError("Untrusted host provisioning lock")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ProvisionError("Host provisioning is already active", 75) from error
            yield
        finally:
            os.close(fd)

    def _account_group_matches(self, found: dict | None) -> bool:
        assert self.document is not None
        shadow = self.accounts.gshadow(SERVICE_ACCOUNT)
        return bool(found and shadow and found["name"] == SERVICE_ACCOUNT
                    and found["gid"] == self.document["gid"]
                    and found["members"] == []
                    and shadow["name"] == SERVICE_ACCOUNT and shadow["locked"] is True
                    and shadow["admins"] == [] and shadow["members"] == [])

    def _account_user_matches(self, found: dict | None) -> bool:
        assert self.document is not None
        expected = self.document["user"]
        return bool(found and found["name"] == SERVICE_ACCOUNT
                    and found["uid"] == expected["uid"]
                    and found["gid"] == expected["gid"]
                    and found["home"] == expected["home"]
                    and found["shell"] == expected["shell"]
                    and found["locked"] is True)

    def _sync_accounts(self) -> None:
        _sync_account_databases(self._path("etc"), self.root_uid)

    def _ensure_accounts(self) -> None:
        assert self.document is not None
        group_record = self.document["group"]
        if self.document["phase"] == "planned":
            if self.accounts.group(SERVICE_ACCOUNT) is not None:
                raise ProvisionError("Foreign CPTR group appeared after planning", 73)
            group_record["state"] = "intent"
            self._transition("group-intent")
        if self.document["phase"] == "group-intent":
            found = self.accounts.group(SERVICE_ACCOUNT)
            if found is None:
                if self.accounts.group_by_gid(group_record["gid"]) is not None:
                    raise ProvisionError("Planned CPTR GID is now occupied", 73)
                self.accounts.add_group(SERVICE_ACCOUNT, group_record["gid"])
                self._sync_accounts()
                self.fault("after_group_add")
                found = self.accounts.group(SERVICE_ACCOUNT)
            if not self._account_group_matches(found):
                raise ProvisionError("CPTR group does not match the journal identity", 73)
            group_record["state"] = "complete"
            self._transition("group-ready")
        elif group_record["state"] == "complete":
            if not self._account_group_matches(self.accounts.group(SERVICE_ACCOUNT)):
                raise ProvisionError("Committed CPTR group identity changed", 73)
        if self.document["phase"] == "group-ready":
            if self.accounts.user(SERVICE_ACCOUNT) is not None:
                raise ProvisionError("Foreign CPTR user appeared after group creation", 73)
            self.document["user"]["state"] = "intent"
            self._transition("user-intent")
        if self.document["phase"] == "user-intent":
            user_record = self.document["user"]
            found = self.accounts.user(SERVICE_ACCOUNT)
            if found is None:
                if self.accounts.user_by_uid(user_record["uid"]) is not None:
                    raise ProvisionError("Planned CPTR UID is now occupied", 73)
                self.accounts.add_user(
                    SERVICE_ACCOUNT, user_record["uid"], user_record["gid"],
                    user_record["home"], user_record["shell"],
                )
                self._sync_accounts()
                self.fault("after_user_add")
                found = self.accounts.user(SERVICE_ACCOUNT)
            if not self._account_user_matches(found):
                raise ProvisionError("CPTR user does not match the journal identity", 73)
            user_record["state"] = "complete"
            self._transition("user-ready")
        elif self.document["user"]["state"] == "complete":
            if not self._account_user_matches(self.accounts.user(SERVICE_ACCOUNT)):
                raise ProvisionError("Committed CPTR user identity changed", 73)
        if self.document["phase"] == "user-ready":
            self._transition("directories")

    def _open_directory(self, path: Path) -> int:
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)

    def _directory_identity(self, path: Path) -> dict[str, int]:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise ProvisionError(f"Expected a real directory: {path}", 73)
        return _identity(info)

    def _marker_payload(self, item: dict) -> bytes:
        assert self.document is not None
        return (
            f"CPTR-ONECLICK-PROVISION\n{self.document['transaction']}\n"
            f"{item['target']}\n"
        ).encode()

    def _create_marker(self, path: Path, item: dict) -> None:
        marker = path / OWNERSHIP_MARKER
        fd = os.open(
            marker,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
        try:
            os.fchown(fd, self.root_uid, self.root_gid)
            os.fchmod(fd, 0o600)
            view = memoryview(self._marker_payload(item))
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        _sync_directory(path)

    def _verify_marker(self, path: Path, item: dict) -> None:
        marker = path / OWNERSHIP_MARKER
        fd = os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.root_uid
                    or info.st_gid != self.root_gid or stat.S_IMODE(info.st_mode) != 0o600
                    or info.st_nlink != 1):
                raise ProvisionError(f"Untrusted ownership marker: {marker}", 73)
            payload = os.read(fd, 4096)
        finally:
            os.close(fd)
        if payload != self._marker_payload(item):
            raise ProvisionError(f"Foreign ownership marker: {marker}", 73)

    def _same_object(self, expected: dict | None, actual: dict) -> bool:
        return bool(expected and expected["dev"] == actual["dev"] and expected["ino"] == actual["ino"])

    def _allowed_partial_directory(self, identity: dict, item: dict) -> bool:
        initial = (self.root_uid, self.root_gid, 0o700)
        changed = (item["uid"], item["gid"], 0o700)
        final = (item["uid"], item["gid"], item["mode"])
        return (identity["uid"], identity["gid"], identity["mode"]) in {initial, changed, final}

    def _make_directory_ready(self, item: dict) -> None:
        assert self.document is not None
        stage = self._path(item["staging"])
        parent = stage.parent
        self._trusted_directory(parent)
        created = False
        if not os.path.lexists(stage):
            if item["stage_identity"] is not None:
                raise ProvisionError(f"Staged directory disappeared: {stage}", 73)
            os.mkdir(stage, 0o700)
            _sync_directory(parent)
            created = True
        fd = self._open_directory(stage)
        try:
            info = os.fstat(fd)
            current = _identity(info)
            if item["stage_identity"] is None:
                if (current["uid"], current["gid"], current["mode"]) != (
                    self.root_uid, self.root_gid, 0o700
                ):
                    raise ProvisionError(f"Unowned staged directory conflict: {stage}", 73)
                if created:
                    self._create_marker(stage, item)
                    self.fault(f"after_directory_marker:{item['target']}")
                self._verify_marker(stage, item)
                if set(os.listdir(stage)) != {OWNERSHIP_MARKER}:
                    raise ProvisionError(f"Unexpected staged directory contents: {stage}", 73)
                item["stage_identity"] = current
                self._save()
            elif not self._same_object(item["stage_identity"], current):
                raise ProvisionError(f"Staged directory identity changed: {stage}", 73)
            elif not self._allowed_partial_directory(current, item):
                raise ProvisionError(f"Staged directory ownership or mode changed: {stage}", 73)
            if os.path.lexists(stage / OWNERSHIP_MARKER):
                self._verify_marker(stage, item)
                if set(os.listdir(stage)) != {OWNERSHIP_MARKER}:
                    raise ProvisionError(f"Unexpected staged directory contents: {stage}", 73)
                os.unlink(stage / OWNERSHIP_MARKER)
                _sync_directory(stage)
            elif os.listdir(stage):
                raise ProvisionError(f"Unexpected staged directory contents: {stage}", 73)
            os.fchown(fd, item["uid"], item["gid"])
            os.fchmod(fd, item["mode"])
            os.fsync(fd)
        finally:
            os.close(fd)
        _sync_directory(parent)
        item["stage_identity"] = self._directory_identity(stage)
        if (item["stage_identity"]["uid"], item["stage_identity"]["gid"],
                item["stage_identity"]["mode"]) != (item["uid"], item["gid"], item["mode"]):
            raise ProvisionError(f"Could not seal staged directory: {stage}")
        item["state"] = "ready"
        self._save()

    def _publish_directory(self, item: dict) -> None:
        assert self.document is not None
        target = self._path(item["target"])
        stage = self._path(item["staging"])
        if item["state"] == "published":
            self._verify_directory(item)
            return
        if item["state"] == "pending":
            if os.path.lexists(target) or os.path.lexists(stage):
                raise ProvisionError(f"Foreign directory conflict: {target}", 73)
            item["state"] = "staging"
            self._save()
        if item["state"] == "staging":
            if os.path.lexists(target):
                raise ProvisionError(f"Directory appeared before publication: {target}", 73)
            self._make_directory_ready(item)
            self.fault(f"after_directory_ready:{item['target']}")
        if item["state"] != "ready":
            raise ProvisionError(f"Invalid directory state for {target}")
        if os.path.lexists(target):
            actual = self._directory_identity(target)
            if (not self._same_object(item["stage_identity"], actual)
                    or (actual["uid"], actual["gid"], actual["mode"]) !=
                    (item["uid"], item["gid"], item["mode"])):
                raise ProvisionError(f"Foreign directory at publication target: {target}", 73)
            if os.listdir(target):
                raise ProvisionError(f"Unexpected contents in incomplete directory: {target}", 73)
            if os.path.lexists(stage):
                raise ProvisionError(f"Unexpected staged directory beside target: {stage}", 73)
        else:
            actual_stage = self._directory_identity(stage)
            if (not self._same_object(item["stage_identity"], actual_stage)
                    or (actual_stage["uid"], actual_stage["gid"], actual_stage["mode"]) !=
                    (item["uid"], item["gid"], item["mode"])):
                raise ProvisionError(f"Staged directory no longer matches journal: {stage}", 73)
            if os.listdir(stage):
                raise ProvisionError(f"Unexpected contents in staged directory: {stage}", 73)
            _rename_noreplace(stage, target)
            _sync_directory(target.parent)
            self.fault(f"after_directory_publish:{item['target']}")
            actual = self._directory_identity(target)
        item["identity"] = actual
        item["state"] = "published"
        self._save()

    def _verify_directory(self, item: dict) -> None:
        target = self._path(item["target"])
        if not item["identity"] or os.path.lexists(self._path(item["staging"])):
            raise ProvisionError(f"Incomplete directory publication: {target}", 73)
        actual = self._directory_identity(target)
        if (not self._same_object(item["identity"], actual)
                or (actual["uid"], actual["gid"], actual["mode"]) !=
                (item["uid"], item["gid"], item["mode"])):
            raise ProvisionError(f"Provisioned directory identity changed: {target}", 73)

    def _publish_state_lock(self) -> None:
        assert self.document is not None
        item = self.document["state_lock"]
        target = self._path(item["target"])
        stage = self._path(item["staging"])
        parent = target.parent
        self._trusted_directory(parent)
        if item["state"] == "published":
            self._verify_state_lock()
            return
        if item["state"] == "pending":
            if os.path.lexists(target) or os.path.lexists(stage):
                raise ProvisionError(f"Foreign state lock conflict: {target}", 73)
            item["state"] = "staging"
            self._save()
        if item["state"] == "staging":
            if os.path.lexists(target):
                raise ProvisionError(f"State lock appeared before publication: {target}", 73)
            if not os.path.lexists(stage):
                if item["stage_identity"] is not None:
                    raise ProvisionError("Staged state lock disappeared", 73)
                fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                try:
                    os.fchown(fd, item["uid"], item["gid"])
                    os.fchmod(fd, item["mode"])
                    marker = self._marker_payload(item)
                    view = memoryview(marker)
                    while view:
                        written = os.write(fd, view)
                        view = view[written:]
                    os.fsync(fd)
                finally:
                    os.close(fd)
                _sync_directory(parent)
                self.fault("after_state_lock_marker")
            info = stage.lstat()
            current = _identity(info)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ProvisionError("Invalid staged state lock", 73)
            if (current["uid"], current["gid"], current["mode"]) != (
                item["uid"], item["gid"], item["mode"]
            ):
                raise ProvisionError("Staged state lock ownership or mode changed", 73)
            if item["stage_identity"] is not None and not self._same_object(item["stage_identity"], current):
                raise ProvisionError("Staged state lock identity changed", 73)
            if item["stage_identity"] is None or info.st_size:
                fd = os.open(stage, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                try:
                    payload = os.read(fd, 4096)
                finally:
                    os.close(fd)
                if payload != self._marker_payload(item):
                    raise ProvisionError("Unowned or malformed staged state lock", 73)
            item["stage_identity"] = current
            if item["state"] == "staging":
                self._save()
            if info.st_size:
                fd = os.open(stage, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                try:
                    os.ftruncate(fd, 0)
                    os.fsync(fd)
                finally:
                    os.close(fd)
                _sync_directory(parent)
            item["state"] = "ready"
            self._save()
        if item["state"] != "ready":
            raise ProvisionError("Invalid state lock phase")
        stage_exists = os.path.lexists(stage)
        target_exists = os.path.lexists(target)
        if target_exists:
            info = target.lstat()
            actual = _identity(info)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink not in (1, 2)
                    or info.st_size != 0 or not self._same_object(item["stage_identity"], actual)
                    or (actual["uid"], actual["gid"], actual["mode"]) !=
                    (item["uid"], item["gid"], item["mode"])):
                raise ProvisionError("Foreign file at state lock target", 73)
            if stage_exists:
                stage_info = stage.lstat()
                stage_identity = _identity(stage_info)
                if (not stat.S_ISREG(stage_info.st_mode) or stage_info.st_size != 0
                        or stage_info.st_nlink != 2
                        or (stage_identity["uid"], stage_identity["gid"], stage_identity["mode"]) !=
                        (item["uid"], item["gid"], item["mode"])
                        or not self._same_object(item["stage_identity"], stage_identity)):
                    raise ProvisionError("Unexpected staged state lock", 73)
                os.unlink(stage)
                _sync_directory(parent)
            actual = _identity(target.lstat())
        else:
            if not stage_exists:
                raise ProvisionError("Staged state lock is missing", 73)
            stage_info = stage.lstat()
            stage_identity = _identity(stage_info)
            if (not stat.S_ISREG(stage_info.st_mode) or stage_info.st_size != 0
                    or stage_info.st_nlink != 1
                    or (stage_identity["uid"], stage_identity["gid"], stage_identity["mode"]) !=
                    (item["uid"], item["gid"], item["mode"])
                    or not self._same_object(item["stage_identity"], stage_identity)):
                raise ProvisionError("Staged state lock no longer matches journal", 73)
            try:
                os.link(stage, target, follow_symlinks=False)
            except FileExistsError as error:
                raise ProvisionError("State lock target appeared concurrently", 73) from error
            _sync_directory(parent)
            self.fault("after_state_lock_publish")
            os.unlink(stage)
            _sync_directory(parent)
            actual = _identity(target.lstat())
        item["identity"] = actual
        item["state"] = "published"
        self._save()

    def _verify_state_lock(self) -> None:
        assert self.document is not None
        item = self.document["state_lock"]
        target = self._path(item["target"])
        if not item["identity"] or os.path.lexists(self._path(item["staging"])):
            raise ProvisionError("Incomplete host lock publication", 73)
        info = target.lstat()
        actual = _identity(info)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != 0
                or not self._same_object(item["identity"], actual)
                or (actual["uid"], actual["gid"], actual["mode"]) !=
                (item["uid"], item["gid"], item["mode"])):
            raise ProvisionError("Provisioned host lock identity changed", 73)

    def _verify_resources(self) -> None:
        assert self.document is not None
        if not self._account_group_matches(self.accounts.group(SERVICE_ACCOUNT)):
            raise ProvisionError("CPTR group no longer matches its journal identity", 73)
        if not self._account_user_matches(self.accounts.user(SERVICE_ACCOUNT)):
            raise ProvisionError("CPTR user no longer matches its journal identity", 73)
        for item in self.document["directories"]:
            if item["state"] != "published":
                raise ProvisionError(f"Directory is not published: {item['target']}", 73)
            self._verify_directory(item)
        if self.document["state_lock"]["state"] != "published":
            raise ProvisionError("Host state lock is not published", 73)
        self._verify_state_lock()

    def _create_or_resume(self, *, resume: bool) -> bool:
        self._trusted_directory(self.journal_path.parent)
        current = self._read_journal()
        if current is None:
            if resume:
                raise ProvisionError("No host provisioning journal exists to resume", 66)
            self.document = self._new_document()
            self._save()
        else:
            if not resume:
                raise ProvisionError("A host transaction exists; use explicit resume", 73)
            self.document = current
        assert self.document is not None
        if self.document["phase"] == "committed":
            self._verify_resources()
            return False
        self._ensure_accounts()
        if self.document["phase"] == "directories":
            for item in self.document["directories"]:
                self._publish_directory(item)
            self._publish_state_lock()
            self._verify_resources()
            self._transition("committed")
            self._verify_resources()
            return True
        raise ProvisionError(f"Cannot resume host transaction in phase {self.document['phase']}")

    def provision(self, *, resume: bool = False) -> bool:
        with self._transaction_lock():
            return self._create_or_resume(resume=resume)

    def verify(self) -> None:
        self._trusted_directory(self.journal_path.parent)
        self.document = self._read_journal()
        if self.document is None or self.document["phase"] != "committed":
            raise ProvisionError("Host provisioning is not committed", 73)
        self._verify_resources()

    def has_journal(self) -> bool:
        self._trusted_directory(self.journal_path.parent)
        return self._read_journal() is not None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--fresh", action="store_true")
    modes.add_argument("--resume", action="store_true")
    modes.add_argument("--verify", action="store_true")
    modes.add_argument("--has-journal", action="store_true")
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit(77)
    transaction = HostProvisioner()
    try:
        if args.verify:
            transaction.verify()
            print("Host provisioning journal and owned resources verified.")
        elif args.has_journal:
            raise SystemExit(0 if transaction.has_journal() else 1)
        else:
            changed = transaction.provision(resume=args.resume)
            print("Fresh host provisioning committed." if changed else "Existing host provisioning verified; no changes made.")
    except ProvisionError as error:
        print(f"Host provisioning failed: {error}", file=sys.stderr)
        raise SystemExit(error.code) from None
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Host provisioning failed: {error}", file=sys.stderr)
        raise SystemExit(65) from None


if __name__ == "__main__":
    if os.geteuid() != 0:
        raise SystemExit(77)
    import runpy
    global_lock = runpy.run_path(str(Path(__file__).resolve().with_name("global-installer-lock.py")))
    with global_lock["locked"]():
        main()
