"""C2 isolated multi-file coordinator. No privileged or live-host operations."""
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import re
import uuid
import threading

spec = importlib.util.spec_from_file_location("rollback", Path(__file__).with_name("rollback-journal.py"))
rb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rb)


class Coordinator:
    """One transaction per private workspace; children must not be operated independently."""

    def __init__(self, root, names, fault=None):
        self.root = Path(os.path.abspath(root))
        self.names = tuple(names)
        self.fault = fault or (lambda _: None)
        if not 1 <= len(self.names) <= 32 or len(set(self.names)) != len(self.names):
            raise rb.RollbackError("Invalid resource count or duplicates")
        if any(not isinstance(n, str) or not rb.NAME_RE.fullmatch(n) for n in self.names):
            raise rb.RollbackError("Invalid resource name")
        rb.inspect_directory(self.root, os.geteuid())
        self.state = self.root / "state"
        self.dest = self.root / "destination"
        self.guard = rb.Transaction(self.state, self.dest, "coordinator")
        self.path = self.state / "coordinator.json"
        self.active = None
        self.children = [rb.Transaction(self.state / ("child-" + str(i)), self.dest, n,
                         fault=lambda point, i=i: self.fault(str(i) + ":" + point),
                         parent_guard=lambda: self.active == threading.get_ident())
                         for i, n in enumerate(self.names)]
        self.ids = None
        self.binding = {"root": rb.identity(self.root.lstat()), "guard": self.guard.binding,
                        "children": [c.binding for c in self.children]}

    def read(self):
        if not os.path.lexists(self.path):
            return None
        fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            import stat
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o600 or st.st_nlink != 1:
                raise rb.RollbackError("Untrusted coordinator journal")
            data = os.read(fd, 65537)
            if len(data) > 65536:
                raise rb.RollbackError("Oversized coordinator journal")
            doc = json.loads(data)
        finally:
            os.close(fd)
        if isinstance(doc, dict) and doc.get("version") == 1:
            raise rb.RollbackError("Legacy coordinator manifest lacks child IDs; preserve workspace")
        if (not isinstance(doc, dict) or set(doc) != {"version", "names", "binding", "phase", "ids"}
                or doc["version"] != 2 or not isinstance(doc["ids"], list)
                or len(doc["ids"]) != len(self.names) or any(not isinstance(i, str) or not rb.TX_RE.fullmatch(i) for i in doc["ids"])
                or len(set(doc["ids"])) != len(self.names) or doc["names"] != list(self.names)
                or doc["binding"] != self.binding
                or doc["phase"] not in ("applying", "rollback", "commit", "rolled-back", "committed")):
            raise rb.RollbackError("Invalid coordinator journal")
        return doc

    def save(self, phase):
        old = self.read()
        allowed = {None: ("applying",), "applying": ("rollback", "commit"),
                   "rollback": ("rolled-back",), "commit": ("committed",)}
        if phase not in allowed.get(old["phase"] if old else None, ()):
            raise rb.RollbackError("Invalid coordinator transition")
        data = json.dumps({"version": 2, "ids": self.ids, "names": list(self.names),
                           "binding": self.binding, "phase": phase}).encode()
        tmp = self.state / (".coordinator-" + uuid.uuid4().hex)
        with rb.journal_temp(tmp) as fd:
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise OSError("Short coordinator journal write")
                view = view[written:]
            os.fsync(fd)
            os.replace(tmp, self.path)
        rb.sync_directory(self.state)
        self.fault("global:" + phase)

    @contextlib.contextmanager
    def locked(self):
        with self.guard.locked():
            self.active = threading.get_ident()
            try:
                yield
            finally:
                self.active = None

    def begin(self, payloads):
        if set(payloads) != set(self.names) or any(not isinstance(v, bytes) for v in payloads.values()):
            raise rb.RollbackError("Invalid payload manifest")
        with self.locked():
            if self.read() is not None or any(c.read() is not None or os.path.lexists(c.target) for c in self.children):
                raise rb.RollbackError("Workspace already used")
            self.ids = [uuid.uuid4().hex for _ in self.children]
            rb.sync_directory(self.state)
            rb.sync_directory(self.root)
            self.save("applying")
            for c, txid in zip(self.children, self.ids):
                c.begin(payloads[c.name], defer_commit=True, transaction_id=txid)
            for c in self.children:
                with c.locked():
                    c.doc = c.read()
                    if c.doc["phase"] != "published" or not c._target_matches():
                        raise rb.RollbackError("Publication verification failed")
            self.save("commit")
            return self._recover()

    def _recover(self):
        doc = self.read()
        if doc is None:
            return "none"
        self.ids = doc["ids"]
        for c, txid in zip(self.children, self.ids):
            child = c.read()
            if child is not None and child["transaction"] != txid:
                raise rb.RollbackError("Foreign child transaction")
            if child is None and doc["phase"] in ("commit", "committed"):
                raise rb.RollbackError("Missing committed child transaction")
        phase = doc["phase"]
        if phase == "applying":
            self.save("rollback")
            phase = "rollback"
        if phase == "rollback":
            rb.sync_directory(self.state)
            for c in reversed(self.children):
                c.rollback()
            self.save("rolled-back")
            return "rolled-back"
        if phase == "rolled-back":
            for c in self.children:
                child = c.read()
                if child is not None and child["phase"] != "rolled-back":
                    raise rb.RollbackError("Inconsistent terminal rollback")
                if os.path.lexists(c.target):
                    raise rb.RollbackError("Unexpected target after rollback")
            rb.sync_directory(self.dest)
            rb.sync_directory(self.state)
            return phase
        if phase in ("commit", "committed"):
            rb.sync_directory(self.state)
            for c in self.children:
                c.commit()
            if phase == "commit":
                self.save("committed")
            return "committed"
        return phase

    def recover(self):
        with self.locked():
            return self._recover()
