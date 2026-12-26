#!/usr/bin/env python3
"""Install local qualification units with durable, ownership-checked recovery."""
import contextlib
import fcntl
import grp
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import uuid

UNITS = ("cptr-backend.service", "cptr-mcp.service")


def sync_dir(path):
    with contextlib.ExitStack() as stack:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        stack.callback(os.close, fd)
        os.fsync(fd)


def trusted(path):
    for entry in (path, *path.parents):
        info = entry.lstat()
        if info.st_uid != 0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
            raise ValueError(f"Untrusted path: {entry}")


class Transaction:
    def __init__(self, state, config, units, gid, run):
        self.state = state
        self.journal = state / "local-units.json"
        self.pending = state / "local-units.next"
        self.targets = (config / "backend.env", config / "mcp.env", *(units / unit for unit in UNITS))
        self.gid = gid
        self.run = run

    def record(self, transaction, phase):
        self.pending.unlink(missing_ok=True)
        with self.pending.open("x") as stream:
            json.dump({"transaction": transaction, "phase": phase}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        self.pending.replace(self.journal)
        sync_dir(self.state)

    def scratch(self, target, transaction):
        return target.with_name(f".{target.name}.oneclick-{transaction}")

    def recover(self):
        if not self.journal.exists():
            sync_dir(self.state)
            return
        entry = json.loads(self.journal.read_text())
        transaction = entry["transaction"]
        phase = entry["phase"]
        if not re.fullmatch(r"[a-f0-9]{32}", transaction) or phase not in {"installing", "committed"}:
            raise ValueError("Invalid local unit journal")
        for target in reversed(self.targets):
            scratch = self.scratch(target, transaction)
            if not scratch.exists():
                continue
            if phase == "installing" and target.exists() and not target.is_symlink():
                if target.samefile(scratch):
                    target.unlink()
                    sync_dir(target.parent)
            scratch.unlink()
            sync_dir(scratch.parent)
        # Retry directory durability even when a prior unlink already succeeded.
        for parent in dict.fromkeys(target.parent for target in self.targets):
            sync_dir(parent)
        if phase == "installing":
            self.run(["systemctl", "daemon-reload"])
        self.journal.unlink()
        sync_dir(self.state)

    def verify(self, bundle):
        if os.path.lexists(self.journal) or os.path.lexists(self.pending):
            raise ValueError("Pending local unit recovery")
        sources = (bundle / "backend.env", bundle / "mcp.env", *(bundle / "units" / unit for unit in UNITS))
        for index, (source, target) in enumerate(zip(sources, self.targets)):
            info = target.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                    or info.st_gid != (0 if index >= 2 else self.gid)
                    or stat.S_IMODE(info.st_mode) != (0o644 if index >= 2 else 0o640)
                    or target.read_bytes() != source.read_bytes()):
                raise ValueError("Existing installation differs from bundle")

    def install(self, bundle):
        self.recover()
        sources = (bundle / "backend.env", bundle / "mcp.env", *(bundle / "units" / unit for unit in UNITS))
        # A completed transaction may be retried only with exactly the same files.
        if all(os.path.lexists(target) for target in self.targets):
            self.verify(bundle)
            self.run(["systemctl", "daemon-reload"])
            return
        for unit in UNITS:
            state = self.run(["systemctl", "show", "-p", "LoadState", "--value", unit])
            if state != "not-found":
                raise ValueError(f"Existing systemd unit: {unit}")
        for target in self.targets:
            if os.path.lexists(target):
                raise ValueError(f"Existing installation file: {target}")
        sources = (bundle / "backend.env", bundle / "mcp.env", *(bundle / "units" / unit for unit in UNITS))
        for source in sources:
            if not source.is_file():
                raise ValueError(f"Missing input file: {source}")
        if sources[0].read_bytes() != b"CPTR_DATA_DIR=/var/lib/cptr/data\n":
            raise ValueError("Backend environment does not match private profile")
        self.run(["systemd-analyze", "verify", *map(str, sources[2:])])
        transaction = uuid.uuid4().hex
        self.record(transaction, "installing")
        try:
            for index, (source, target) in enumerate(zip(sources, self.targets)):
                scratch = self.scratch(target, transaction)
                with scratch.open("xb") as stream:
                    os.fchown(stream.fileno(), -1, 0 if index >= 2 else self.gid)
                    os.fchmod(stream.fileno(), 0o644 if index >= 2 else 0o640)
                    stream.write(source.read_bytes())
                    stream.flush()
                    os.fsync(stream.fileno())
                os.link(scratch, target)
                sync_dir(target.parent)
            self.run(["systemctl", "daemon-reload"])
            self.record(transaction, "committed")
        finally:
            self.recover()


def run(command):
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def interrupted(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    if os.geteuid() != 0 or not (len(sys.argv) == 2 or (len(sys.argv) == 3 and sys.argv[1] == "--verify")):
        raise SystemExit("Usage (root): install-local-units.sh BUNDLE | --recover")
    os.umask(0o077)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, interrupted)
    config = Path("/etc/cptr")
    units = Path("/etc/systemd/system")
    state = Path("/var/lib/cptr-oneclick")
    trusted(state.parent)
    state.mkdir(mode=0o700, exist_ok=True)
    trusted(state)
    if stat.S_IMODE(state.stat().st_mode) != 0o700:
        raise ValueError("Transaction directory must have mode 0700")
    sync_dir(state.parent)
    fd = os.open(state / "lock",
                 os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "w") as lock:
        info = os.fstat(lock.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("Untrusted installation lock")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        trusted(config)
        trusted(units)
        recovery = sys.argv[1] == "--recover"
        transaction = Transaction(state, config, units, 0 if recovery else grp.getgrnam("cptr").gr_gid, run)
        if recovery:
            transaction.recover()
            print("Local unit recovery complete.")
            return
        bundle = Path(sys.argv[-1]).resolve(strict=True)
        if not re.fullmatch(r"/opt/cptr/releases/[a-zA-Z0-9_-]+/bundle", str(bundle)):
            raise ValueError("Bundle must reside under /opt/cptr/releases")
        trusted(bundle)
        for entry in bundle.rglob("*"):
            trusted(entry)
            if not (entry.is_file() or entry.is_dir()):
                raise ValueError(f"Unsupported bundle entry: {entry}")
        if sys.argv[1] == "--verify":
            transaction.verify(bundle)
            return
        transaction.install(bundle)
        print("Local units installed. Start and enable remain gated.")


if __name__ == "__main__":
    try:
        if os.geteuid() != 0:
            raise SystemExit(77)
        import runpy
        global_lock = runpy.run_path(str(Path(__file__).resolve().with_name("global-installer-lock.py")))
        with global_lock["locked"]():
            main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Local unit transaction failed: {error}") from None
