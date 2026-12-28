"""Same-schema generation switch decision engine.

No live-host entry point: the authorized adapter must authenticate both sealed
releases, prove a consistent database snapshot and schema compatibility, and
own all activation/recovery effects. It must make activation idempotent and
classify an interrupted, owned switch as 'transition', never as 'foreign'.
There is deliberately no downgrade migration or implicit database restore.
"""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import uuid

PHASES = {"preparing", "prepared", "switching", "committed",
          "rolling-back", "rolled-back"}
TRANSITIONS = {"preparing": {"preparing", "prepared"}, "prepared": {"switching"},
               "switching": {"committed", "rolling-back"},
               "committed": {"rolling-back"}, "rolling-back": {"rolled-back"},
               "rolled-back": set()}
DIGEST = re.compile(r"[a-f0-9]{64}\Z")


class GenerationError(RuntimeError):
    pass


def identity(info):
    return [info.st_dev, info.st_ino]


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def generation(value):
    if (not isinstance(value, dict) or set(value) != {"release", "artifact_digest", "schema"}
            or not isinstance(value["release"], str)
            or not re.fullmatch(r"/opt/cptr/releases/[A-Za-z0-9_-]+", value["release"])
            or not isinstance(value["artifact_digest"], str)
            or not DIGEST.fullmatch(value["artifact_digest"])
            or not isinstance(value["schema"], str)
            or not re.fullmatch(r"[0-9]{4}", value["schema"])):
        raise GenerationError("Invalid release generation binding")
    return dict(value)


class Transaction:
    def __init__(self, state, old, new, adapter, *, fault=lambda _: None):
        self.state = Path(os.path.abspath(state))
        self.uid = os.geteuid()
        info = self.state.lstat()
        self.binding = identity(info)
        self.check_state()
        self.old, self.new = generation(old), generation(new)
        if (self.old["release"] == self.new["release"] or
                self.old["artifact_digest"] == self.new["artifact_digest"] or
                self.old["schema"] != self.new["schema"]):
            raise GenerationError("Distinct authenticated same-schema generations required")
        self.adapter, self.fault = adapter, fault
        self.path = self.state / "generation.json"

    def check_state(self):
        st = self.state.lstat()
        if (not stat.S_ISDIR(st.st_mode) or st.st_uid != self.uid or
                stat.S_IMODE(st.st_mode) != 0o700 or identity(st) != self.binding):
            raise GenerationError("Untrusted or changed generation state directory")
        if any(parent.is_symlink() for parent in self.state.parents):
            raise GenerationError("Symlink ancestor in generation state")

    def check_file(self, fd):
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != self.uid or
                stat.S_IMODE(st.st_mode) != 0o600 or st.st_nlink != 1):
            raise GenerationError("Untrusted generation state file")

    @contextlib.contextmanager
    def locked(self):
        self.check_state()
        fd = os.open(self.state / "generation.lock",
                     os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            self.check_file(fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.check_state()
            sync_directory(self.state)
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
                raw = stream.read(16385)
            if len(raw) > 16384:
                raise GenerationError("Oversized generation journal")
            try:
                doc = json.loads(raw)
            except (ValueError, UnicodeError) as exc:
                raise GenerationError("Invalid generation journal") from exc
        finally:
            os.close(fd)
        if (not isinstance(doc, dict) or set(doc) !=
                {"version", "id", "binding", "old", "new", "phase", "snapshot"}
                or type(doc["version"]) is not int or doc["version"] != 1
                or not isinstance(doc["id"], str) or not re.fullmatch(r"[a-f0-9]{32}", doc["id"])
                or doc["binding"] != self.binding or doc["old"] != self.old or doc["new"] != self.new
                or not isinstance(doc["phase"], str) or doc["phase"] not in PHASES):
            raise GenerationError("Generation journal binding or decision mismatch")
        snap = doc["snapshot"]
        if ((doc["phase"] == "preparing" and snap is not None)
                or (doc["phase"] != "preparing" and
                    (not isinstance(snap, str) or not DIGEST.fullmatch(snap)))):
            raise GenerationError("Invalid generation snapshot evidence")
        return doc

    def save(self, doc, phase, snapshot=None):
        self.check_state()
        if phase not in TRANSITIONS[doc["phase"]]:
            raise GenerationError("Invalid generation phase transition")
        record = dict(doc, phase=phase)
        if snapshot is not None:
            record["snapshot"] = snapshot
        tmp = self.state / (".generation-" + uuid.uuid4().hex)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        owned = os.fstat(fd)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(json.dumps(record, sort_keys=True).encode())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
            sync_directory(self.state)
        except BaseException:
            if os.path.lexists(tmp):
                current = tmp.lstat()
                if identity(current) == identity(owned) and current.st_nlink == 1:
                    tmp.unlink()
                    sync_directory(self.state)
            raise
        self.fault(phase)
        return record

    def owned(self, allowed):
        current = self.adapter.current_generation()
        if current not in allowed:
            raise GenerationError("Refusing unowned or unexpected active generation")
        return current

    def restore_old(self, doc):
        self.adapter.verify_snapshot(doc["snapshot"])
        if self.owned({"old", "new", "transition"}) != "old":
            self.adapter.activate("old")
            self.fault("activated:old")
        self.adapter.verify("old")
        return self.save(doc, "rolled-back")["phase"]

    def run(self, mode):
        if mode not in ("fresh", "resume", "verify", "status", "rollback"):
            raise GenerationError("Invalid generation transaction mode")
        with self.locked():
            doc = self.read()
            # Reject an altered journal binding before any adapter operation.
            self.adapter.validate_inputs(self.old, self.new)
            if mode == "status":
                return doc["phase"] if doc else "none"
            if mode == "fresh":
                if doc is not None:
                    raise GenerationError("Existing generation transaction")
                self.owned({"old"})
                self.adapter.verify("old")
                doc = dict(version=1, id=uuid.uuid4().hex, binding=self.binding,
                           old=self.old, new=self.new, phase="preparing", snapshot=None)
                doc = self.save(doc, "preparing")
            elif doc is None:
                raise GenerationError("Missing generation transaction")
            if mode == "verify":
                if doc["phase"] not in {"committed", "rolled-back"}:
                    raise GenerationError("Generation transaction not terminal")
            if mode == "rollback":
                if doc["phase"] == "committed":
                    self.owned({"new"})
                    self.adapter.verify_snapshot(doc["snapshot"])
                    doc = self.save(doc, "rolling-back")
                elif doc["phase"] not in {"rolling-back", "rolled-back"}:
                    raise GenerationError("Rollback requires committed generation")
            if doc["phase"] in {"committed", "rolled-back"}:
                label = "new" if doc["phase"] == "committed" else "old"
                self.owned({label})
                self.adapter.verify(label)
                return doc["phase"]
            if doc["phase"] == "preparing":
                self.owned({"old"})
                self.adapter.verify("old")
                snap = self.adapter.snapshot()
                if not isinstance(snap, str) or not DIGEST.fullmatch(snap):
                    raise GenerationError("Invalid snapshot digest")
                self.adapter.verify_snapshot(snap)
                doc = self.save(doc, "prepared", snap)
            if doc["phase"] == "prepared":
                self.owned({"old"})
                self.adapter.verify_snapshot(doc["snapshot"])
                doc = self.save(doc, "switching")
            if doc["phase"] == "switching":
                self.adapter.verify_snapshot(doc["snapshot"])
                current = self.owned({"old", "new", "transition"})
                try:
                    if current != "new":
                        self.adapter.activate("new")
                        self.fault("activated:new")
                    self.adapter.verify("new")
                except Exception as exc:
                    doc = self.save(doc, "rolling-back")
                    self.restore_old(doc)
                    raise GenerationError("Failed candidate readiness; old generation restored") from exc
                return self.save(doc, "committed")["phase"]
            if doc["phase"] == "rolling-back":
                return self.restore_old(doc)
            raise GenerationError("Unreachable generation decision")
