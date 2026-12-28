#!/usr/bin/env python3
"""C1: durable, fail-closed rollback of explicitly journalled private files.

This primitive deliberately has no live-host installer entry point. A caller must
supply an exclusive private state directory and pre-existing, private target
parent. Only files newly published by this transaction may be undone.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid

STATES = {"planned": "publishing", "publishing": "published",
          "published": "committing", "committing": "committed",
          "committed": None, "rolling-back": "rolled-back", "rolled-back": None}
JOURNAL = "rollback.json"
LOCK = "rollback.lock"
TX_RE = re.compile(r"[0-9a-f]{32}\Z")
NAME_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}\Z")
MAX_JOURNAL = 8192


class RollbackError(ValueError):
    pass


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextlib.contextmanager
def journal_temp(path):
    """Clean only the inode created by this invocation before publication."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        owned = identity(os.fstat(fd))
        try:
            yield fd
        finally:
            os.close(fd)
    except BaseException:
        if os.path.lexists(path):
            info = path.lstat()
            if identity(info) != owned or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise RollbackError("Foreign journal temporary file: preserve")
            path.unlink()
            sync_directory(path.parent)
        raise


def inspect_directory(path, uid):
    for ancestor in path.parents:
        if ancestor.is_symlink():
            raise RollbackError(f"Symlink ancestor: {ancestor}")
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
            or info.st_uid != uid or info.st_mode & 0o077):
        raise RollbackError(f"Untrusted private directory: {path}")


def identity(info):
    return {"dev": info.st_dev, "ino": info.st_ino}


def check_identity(value):
    return (isinstance(value, dict) and set(value) == {"dev", "ino"}
            and all(type(v) is int and v > 0 for v in value.values()))


class Transaction:
    """Private one-file publication; recovery never modifies an unowned target."""

    def __init__(self, state, target_dir, name, *, fault=None, parent_guard=None):
        self.state = Path(os.path.abspath(state))
        self.target_dir = Path(os.path.abspath(target_dir))
        self.name = name
        self.fault = fault or (lambda _: None)
        self.uid = os.geteuid()
        if self.uid == 0:
            raise RollbackError("Run isolated transaction as a non-root owner")
        if not NAME_RE.fullmatch(name) or name.startswith(".") or name in {".", ".."}:
            raise RollbackError("Invalid target name")
        inspect_directory(self.state, self.uid)
        inspect_directory(self.target_dir, self.uid)
        if self.state.resolve(strict=True) == self.target_dir.resolve(strict=True):
            raise RollbackError("State and destination must differ")
        self.binding = {"state": identity(self.state.lstat()), "destination": identity(self.target_dir.lstat())}
        self.target = self.target_dir / name
        self.journal = self.state / JOURNAL
        self.lock = self.state / LOCK
        self.doc = None
        self.parent_guard = parent_guard

    @contextlib.contextmanager
    def locked(self):
        if self.state.name.startswith('child-'):
            if self.parent_guard is None or not self.parent_guard():
                raise RollbackError('Parent coordinator authorization required')
        fd = os.open(self.lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.uid
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                raise RollbackError("Untrusted rollback lock")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for path, key in ((self.state, "state"), (self.target_dir, "destination")):
                inspect_directory(path, self.uid)
                if identity(path.lstat()) != self.binding[key]:
                    raise RollbackError("Directory identity changed")
            yield
        finally:
            os.close(fd)

    def validate(self, doc):
        if isinstance(doc, dict) and doc.get('version') == 1:
            raise RollbackError('Legacy journal lacks directory binding; preserve workspace and use pinned C1 recovery only after manual identity verification')
        if not isinstance(doc, dict) or set(doc) != {"version", "transaction", "phase", "target", "identity", "digest", "binding"}:
            raise RollbackError("Invalid rollback journal shape")
        if (type(doc["version"]) is not int or doc["version"] != 2
                or doc["binding"] != self.binding
                or not isinstance(doc["transaction"], str) or not TX_RE.fullmatch(doc["transaction"])
                or doc["phase"] not in STATES or doc["target"] != self.name
                or (doc["identity"] is not None and not check_identity(doc["identity"]))
                or (doc["digest"] is not None and (not isinstance(doc["digest"], str)
                    or not re.fullmatch(r"[a-f0-9]{64}", doc["digest"])))):
            raise RollbackError("Invalid rollback journal header")
        phase = doc["phase"]
        if (phase in {"planned", "publishing"} and doc["identity"] is not None
                or phase in {"published", "committing", "committed"} and doc["identity"] is None
                or (doc["identity"] is None) != (doc["digest"] is None)):
            raise RollbackError("Inconsistent rollback journal state")
        return doc

    def read(self):
        if not os.path.lexists(self.journal):
            return None
        fd = os.open(self.journal, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.uid
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                    or info.st_size > MAX_JOURNAL):
                raise RollbackError("Untrusted rollback journal")
            data = os.read(fd, MAX_JOURNAL + 1)
            if len(data) > MAX_JOURNAL:
                raise RollbackError("Oversized rollback journal")
        finally:
            os.close(fd)
        try:
            return self.validate(json.loads(data))
        except (UnicodeError, json.JSONDecodeError, TypeError) as exc:
            raise RollbackError("Malformed rollback journal") from exc

    def save(self):
        self.validate(self.doc)
        payload = (json.dumps(self.doc, sort_keys=True, separators=(",", ":")) + "\n").encode()
        tmp = self.state / (".rollback-" + uuid.uuid4().hex)
        with journal_temp(tmp) as fd:
            view = memoryview(payload)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise OSError('Short journal write')
                view = view[written:]
            os.fsync(fd)
            # Keep a single durable journal as the transaction's authority.
            if os.path.lexists(self.journal):
                old = self.read()
                if old["transaction"] != self.doc["transaction"]:
                    raise RollbackError("Foreign rollback transaction")
            os.replace(tmp, self.journal)
        sync_directory(self.state)
        self.fault("after_journal:" + self.doc["phase"])

    def transition(self, phase):
        current = self.doc["phase"] if self.doc is not None else None
        allowed = STATES.get(current) == phase or (
            phase == "rolling-back" and current in {"planned", "publishing", "published"}
        )
        if not allowed:
            raise RollbackError("Invalid rollback transition")
        self.doc = {**self.doc, "phase": phase}
        self.save()

    def _staged(self):
        return self.state / ("payload-" + self.doc["transaction"])

    def _matches_file(self, path, *, max_links=2):
        if not os.path.lexists(path) or self.doc["identity"] is None:
            return False
        info = path.lstat()
        if not (stat.S_ISREG(info.st_mode) and info.st_uid == self.uid
                and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_nlink <= max_links
                and identity(info) == self.doc["identity"]):
            return False
        digest = hashlib.sha256()
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if identity(os.fstat(fd)) != self.doc["identity"]:
                return False
            while True:
                block = os.read(fd, 65536)
                if not block:
                    break
                digest.update(block)
        finally:
            os.close(fd)
        return digest.hexdigest() == self.doc["digest"]

    def _target_matches(self):
        return self._matches_file(self.target)

    def begin(self, payload, *, defer_commit=False, transaction_id=None):
        if transaction_id is not None and (not isinstance(transaction_id, str) or not TX_RE.fullmatch(transaction_id)):
            raise RollbackError("Invalid transaction ID")
        if not isinstance(payload, bytes):
            raise RollbackError("Payload must be bytes")
        with self.locked():
            if self.read() is not None:
                raise RollbackError("Existing rollback journal: recover explicitly")
            if os.path.lexists(self.target):
                raise RollbackError("Refusing to replace existing destination")
            self.doc = {"version": 2, "binding": self.binding, "transaction": transaction_id or uuid.uuid4().hex,
                        "phase": "planned", "target": self.name, "identity": None, "digest": None}
            self.save()
            self.transition("publishing")
            staged = self._staged()
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            try:
                view = memoryview(payload)
                while view:
                    written = os.write(fd, view)
                    if written <= 0:
                        raise OSError("Short payload write")
                    view = view[written:]
                os.fsync(fd)
                self.doc["identity"] = identity(os.fstat(fd))
                self.doc["digest"] = hashlib.sha256(payload).hexdigest()
            finally:
                os.close(fd)
            sync_directory(self.state)
            self.fault("after_stage")
            # Publishing-intent contains no identity yet; recover will remove only
            # the private staged path, never an external destination.
            if os.path.lexists(self.target):
                raise RollbackError("Destination appeared during staging")
            self.doc["phase"] = "published"
            self.save()
            os.link(staged, self.target, follow_symlinks=False)
            sync_directory(self.target_dir)
            self.fault("after_publish")
            if not defer_commit:
                self._commit_locked()
            return self.doc["transaction"]

    def _commit_locked(self):
        if self.doc is None or self.doc["phase"] not in {"published", "committing", "committed"}:
            raise RollbackError("No publication eligible for commit")
        if not self._target_matches():
            raise RollbackError("Committed target identity or contents changed")
        staged = self._staged()
        if os.path.lexists(staged) and not self._matches_file(staged):
            raise RollbackError("Committed staging identity or contents changed")
        sync_directory(self.target_dir)
        if self.doc["phase"] == "published":
            self.transition("committing")
        if self.doc["phase"] == "committing":
            self.transition("committed")
        if os.path.lexists(staged):
            staged.unlink()
        sync_directory(self.state)
        return "committed"

    def commit(self):
        """Finish a publication only after the caller has durably decided to commit."""
        with self.locked():
            self.doc = self.read()
            return self._commit_locked()

    def _rollback_locked(self):
        if self.doc is None:
            return False
        if self.doc["phase"] == "rolled-back":
            if os.path.lexists(self.target) or os.path.lexists(self._staged()):
                raise RollbackError("Unexpected file after rollback")
            sync_directory(self.target_dir)
            sync_directory(self.state)
            return False
        if self.doc["phase"] in {"committing", "committed"}:
            raise RollbackError("Committed publication cannot be rolled back")
        staged = self._staged()
        if self.doc["phase"] != "rolling-back":
            self.transition("rolling-back")
        if os.path.lexists(self.target):
            if not self._target_matches():
                raise RollbackError("Foreign or modified target: refusing removal")
            self.target.unlink()
            sync_directory(self.target_dir)
            self.fault("after_target_removal")
        if os.path.lexists(staged):
            info = staged.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.uid
                    or stat.S_IMODE(info.st_mode) != 0o600
                    or (self.doc["identity"] is not None and not self._matches_file(staged))):
                raise RollbackError("Foreign staged file: refusing removal")
            staged.unlink()
            sync_directory(self.state)
        sync_directory(self.target_dir)
        sync_directory(self.state)
        self.transition("rolled-back")
        return True

    def rollback(self):
        with self.locked():
            self.doc = self.read()
            return self._rollback_locked()

    def recover(self):
        """Explicitly roll back unfinished work or finish a durable commit intent."""
        with self.locked():
            self.doc = self.read()
            if self.doc is None:
                return "none"
            if self.doc["phase"] == "rolled-back":
                self._rollback_locked()
                return "rolled-back"
            if self.doc["phase"] not in {"committing", "committed"}:
                self._rollback_locked()
                return "rolled-back"
            return self._commit_locked()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state")
    parser.add_argument("target_dir")
    parser.add_argument("name")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--rollback", action="store_true")
    mode.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    tx = Transaction(args.state, args.target_dir, args.name)
    if args.recover:
        print("Recovery: " + tx.recover())
    else:
        print("Rolled back" if tx.rollback() else "No pending rollback")


if __name__ == "__main__":
    main()
