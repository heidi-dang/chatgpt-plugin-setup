"""Isolated development bundle adapter; never installs host units or live data."""
import argparse
import importlib.util
import os
from pathlib import Path
import stat
import sqlite3
import runpy

spec = importlib.util.spec_from_file_location("coordinator", Path(__file__).with_name("transaction-coordinator.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

NAMES = ("backend.env", "mcp.env", "cptr-backend.service", "cptr-mcp.service")

def install(root, bundle):
    root, bundle = Path(root).absolute(), Path(bundle).absolute()
    if os.geteuid() == 0:
        raise ValueError('Isolated installer requires non-root owner')
    mod.rb.inspect_directory(root, os.geteuid())
    if root == bundle or root in bundle.parents or bundle in root.parents:
        raise ValueError('Bundle and workspace must be separate')
    mod.rb.inspect_directory(bundle, os.geteuid())
    payloads = {}
    for name in NAMES:
        fd = os.open(bundle / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                raise ValueError("Untrusted isolated bundle file")
            payloads[name] = stream.read(1048577)
            if len(payloads[name]) > 1048576:
                raise ValueError("Oversized isolated bundle file")
    return mod.Coordinator(root, NAMES).begin(payloads)

def recover(root):
    return mod.Coordinator(root, NAMES).recover()

class HostResumeAdapter:
    """Delegate only explicit resume and verification to the existing provisioner.
    Never compensate accounts or directories. Caller supplies the provisioner.
    """
    def __init__(self, provisioner):
        self.provisioner = provisioner

    def resume(self):
        if not self.provisioner.has_journal():
            raise ValueError("Existing host journal required")
        self.provisioner.provision(resume=True)
        self.provisioner.verify()
        return "verified"

    def verify(self):
        self.provisioner.verify()
        return "verified"


class DatabaseResumeAdapter:
    """Read-only qualification of an already published isolated snapshot.
    Missing or ambiguous publications require explicit operator inspection.
    """
    def __init__(self, workspace, name):
        self.workspace = Path(workspace).absolute()
        if not mod.rb.NAME_RE.fullmatch(name):
            raise ValueError("Invalid snapshot name")
        self.path = self.workspace / name
        if os.geteuid() == 0:
            raise ValueError("Non-root isolated snapshot required")
        mod.rb.inspect_directory(self.workspace, os.geteuid())
        if self.workspace.resolve().is_relative_to(Path("/var/lib/cptr")):
            raise ValueError("Live CPTR directory prohibited")
        self.binding = mod.rb.identity(self.workspace.lstat())

    def resume(self):
        mod.rb.inspect_directory(self.workspace, os.geteuid())
        if mod.rb.identity(self.workspace.lstat()) != self.binding:
            raise ValueError("Snapshot directory changed")
        info = self.path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise ValueError("Untrusted snapshot")
        if set(self.workspace.iterdir()) != {self.path}:
            raise ValueError("Ambiguous snapshot directory")
        validate = runpy.run_path(str(Path(__file__).with_name("sqlite-restore.py")))["validate"]
        with __import__("contextlib").closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Snapshot integrity failure")
            validate(db)
        after = self.path.lstat()
        if (mod.rb.identity(after) != mod.rb.identity(info)
                or (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                or set(self.workspace.iterdir()) != {self.path}):
            raise ValueError("Snapshot changed")
        return "verified"


def qualify_recovery(root, *, host=None, database=None):
    """Resolve file decision first; verify independent prerequisites only on commit.

    Host resume remains explicit and separate: no implicit privileged effects.
    A failed prerequisite never reverses a durable file commit.
    """
    outcome = recover(root)
    if outcome != "committed":
        return outcome
    if host is not None:
        host.verify()
    if database is not None:
        database.resume()
    return "verified"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--bundle")
    mode.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    print(recover(args.workspace) if args.recover else install(args.workspace, args.bundle))
