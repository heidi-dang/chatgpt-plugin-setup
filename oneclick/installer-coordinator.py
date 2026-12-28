"""Resume-only installer decision engine; adapters must be idempotent.
No privileged operations are performed by this module itself.
"""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import uuid

STEPS = ("toolchain", "host", "database", "bundle", "units")
LIMIT = 65536


class InstallerError(RuntimeError):
    pass


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Installer:
    def __init__(self, state, manifest, adapters, fault=lambda point: None):
        self.state = Path(state)
        self.uid = os.geteuid()
        info = self.state.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != self.uid or stat.S_IMODE(info.st_mode) != 0o700:
            raise InstallerError("Untrusted installer state")
        self.binding = (info.st_dev, info.st_ino)
        if not isinstance(manifest, dict) or set(manifest) not in ({"release", "node", "node_digest", "uv_digest"}, {"release", "node", "node_digest", "uv_digest", "release_tuple"}, {"release", "node", "node_digest", "uv_digest", "release_tuple", "artifact_digest"}):
            raise InstallerError("Invalid manifest")
        for key, pattern in (("release", r"/opt/cptr/releases/[A-Za-z0-9_-]+"), ("node", r"22\.[0-9]+\.[0-9]+"), ("node_digest", r"[a-f0-9]{64}"), ("uv_digest", r"[a-f0-9]{64}")):
            if not isinstance(manifest[key], str) or not re.fullmatch(pattern, manifest[key]):
                raise InstallerError("Invalid manifest field: " + key)
        if "release_tuple" in manifest and (not isinstance(manifest["release_tuple"], str) or not re.fullmatch(r"[a-f0-9]{40}( [a-f0-9]{40}){2}", manifest["release_tuple"])):
            raise InstallerError("Invalid release tuple")
        if "artifact_digest" in manifest and (not isinstance(manifest["artifact_digest"], str) or not re.fullmatch(r"[a-f0-9]{64}", manifest["artifact_digest"])):
            raise InstallerError("Invalid artifact digest")
        if tuple(adapters) != STEPS:
            raise InstallerError("Invalid adapter order")
        self.manifest = dict(manifest)
        self.adapters = adapters
        self.fault = fault
        self.path = self.state / "installer.json"

    def check_state(self):
        info = self.state.lstat()
        if (info.st_dev, info.st_ino) != self.binding or not stat.S_ISDIR(info.st_mode) or info.st_uid != self.uid or stat.S_IMODE(info.st_mode) != 0o700:
            raise InstallerError("Installer state changed")

    def check_file(self, fd):
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != self.uid or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
            raise InstallerError("Untrusted installer file")

    @contextlib.contextmanager
    def locked(self):
        self.check_state()
        fd = os.open(self.state / "installer.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            self.check_file(fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.check_state()
            sync(self.state)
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
                raise InstallerError("Oversized installer journal")
            doc = json.loads(raw)
        finally:
            os.close(fd)
        if not isinstance(doc, dict) or set(doc) != {"version", "id", "manifest", "binding", "phase", "next"}:
            raise InstallerError("Invalid installer journal")
        if type(doc["version"]) is not int or doc["version"] != 1 or doc["manifest"] != self.manifest or doc["binding"] != list(self.binding):
            raise InstallerError("Installer journal binding mismatch")
        if not isinstance(doc["id"], str) or not re.fullmatch(r"[a-f0-9]{32}", doc["id"]):
            raise InstallerError("Invalid transaction identity")
        n = doc["next"]
        if type(n) is not int or not 0 <= n <= len(STEPS) or doc["phase"] not in ("applying", "commit", "committed") or (doc["phase"] != "applying" and n != len(STEPS)):
            raise InstallerError("Invalid installer decision")
        return doc

    def save(self, doc):
        self.check_state()
        tmp = self.state / (".installer-" + uuid.uuid4().hex)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        owned = os.fstat(fd)
        try:
            try:
                data = memoryview(json.dumps(doc, sort_keys=True).encode())
                while data:
                    n = os.write(fd, data)
                    if n <= 0:
                        raise OSError("Zero journal write")
                    data = data[n:]
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp, self.path)
            sync(self.state)
        except BaseException:
            if os.path.lexists(tmp):
                info = tmp.lstat()
                if (info.st_dev, info.st_ino) == (owned.st_dev, owned.st_ino) and info.st_nlink == 1:
                    tmp.unlink()
                    sync(self.state)
            raise

    def run(self, mode):
        if mode not in ("fresh", "resume", "verify", "status"):
            raise InstallerError("Invalid mode")
        with self.locked():
            doc = self.read()
            if mode == "status":
                return "none" if doc is None else doc["phase"]
            if mode == "fresh":
                if doc is not None:
                    raise InstallerError("Existing installer transaction; resume explicitly")
                doc = dict(version=1, id=uuid.uuid4().hex, manifest=self.manifest, binding=list(self.binding), phase="applying", next=0)
                self.save(doc)
                self.fault("intent")
            elif doc is None:
                raise InstallerError("Missing installer transaction")
            if mode == "verify" and doc["phase"] != "committed":
                raise InstallerError("Installation not committed")
            for name in STEPS[:doc["next"]]:
                self.adapters[name].verify(self.manifest)
            if doc["phase"] == "applying":
                for index in range(doc["next"], len(STEPS)):
                    name = STEPS[index]
                    self.fault("before:" + name)
                    self.adapters[name].apply(self.manifest)
                    self.fault("after:" + name)
                    self.adapters[name].verify(self.manifest)
                    doc["next"] = index + 1
                    self.save(doc)
                    self.fault("recorded:" + name)
                doc["phase"] = "commit"
                self.save(doc)
                self.fault("commit")
            if doc["phase"] == "commit":
                for name in STEPS:
                    self.adapters[name].verify(self.manifest)
                doc["phase"] = "committed"
                self.save(doc)
                self.fault("committed")
            return "committed"
