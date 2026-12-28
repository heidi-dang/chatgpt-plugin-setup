#!/usr/bin/env python3
"""Single SQLite database snapshot; not a full host or encrypted backup."""
import argparse
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import time
from contextlib import closing


def backup(source, destination, *, validate=None):
    source, destination = Path(source), Path(destination)
    if os.geteuid() == 0:
        raise ValueError("run as the database owner, not root")
    st = source.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
        raise ValueError("source must be an owned regular database")
    source = source.resolve(strict=True)
    parent = destination.parent
    # Never publish into a SQLite sidecar name, even if currently absent.
    if parent.resolve(strict=True) == source.parent and destination.name in {
        source.name, *(source.name + suffix for suffix in ("-wal", "-shm", "-journal"))
    }:
        raise ValueError("destination conflicts with source database")
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if st.st_uid != os.geteuid() or st.st_mode & 0o077:
            raise ValueError("backup directory must be private and owned")
        if os.path.lexists(destination):
            raise FileExistsError("backup already exists")
        # Anchor publication and staging to the opened private directory.
        anchored = Path(f"/proc/self/fd/{fd}")
        with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=anchored) as tmp:
            staged = Path(tmp) / "snapshot.sqlite"
            deadline = time.monotonic() + 60
            def progress(status, remaining, total):
                if time.monotonic() > deadline:
                    raise TimeoutError("snapshot deadline exceeded")
            with closing(sqlite3.connect(source.absolute().as_uri() + "?mode=ro", uri=True, timeout=5)) as src:
                with closing(sqlite3.connect(staged, timeout=5)) as dst:
                    src.backup(dst, pages=128, progress=progress, sleep=0.05)
                    if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                        raise ValueError("snapshot journal mode")
                    if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                        raise ValueError("snapshot integrity check failed")
                    if validate is not None:
                        validate(dst)
            os.chmod(staged, 0o600)
            with staged.open("rb") as stream:
                os.fsync(stream.fileno())
            # Hard-link publication is atomic and refuses existing destinations.
            os.link(staged, destination.name, dst_dir_fd=fd)
            os.fsync(fd)
        os.fsync(fd)
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("destination")
    args = parser.parse_args()
    try:
        backup(args.source, args.destination)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Snapshot failed ({type(exc).__name__}); inspect destination before retrying.\n")
    print("SQLite snapshot published; full host backup remains unqualified.")


if __name__ == "__main__":
    main()
