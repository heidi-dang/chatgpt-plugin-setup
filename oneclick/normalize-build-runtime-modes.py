#!/usr/bin/env python3
"""Narrow modes on UV's generated private copies before the strict seal scan.

UV copies upstream wheel modes and creates lock files with writable group/other
bits, independent of umask. Only this build's private generated runtime trees
are eligible; never follow symlinks or change shared hardlinks.
"""
import os
from pathlib import Path
import stat
import sys


def private_dir(path, uid):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError(f"Runtime normalization requires private builder directory: {path} (mode {stat.S_IMODE(info.st_mode):04o})")


def normalize(stage):
    uid = os.geteuid()
    if uid == 0:
        raise ValueError("Runtime normalization must be unprivileged")
    stage = Path(os.path.abspath(stage))
    if any(p.is_symlink() for p in (stage, *stage.parents)):
        raise ValueError("Unsafe runtime staging path")
    private_dir(stage, uid)
    private_dir(stage / "computer", uid)
    changes = []
    for root in (stage / "computer/.venv", stage / "python-runtime"):
        private_dir(root, uid)
        for directory, dirs, files, fd in os.fwalk(root, follow_symlinks=False):
            for name in dirs + files:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if info.st_uid != uid:
                    raise ValueError("Foreign runtime resource")
                if stat.S_ISLNK(info.st_mode):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if info.st_mode & 0o022:
                        raise ValueError("Writable runtime directory")
                    continue
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError("Unexpected runtime resource")
                if info.st_mode & 0o022:
                    if info.st_nlink != 1 or info.st_mode & 0o7000:
                        raise ValueError("Shared or special runtime file")
                    relative = Path(directory).relative_to(stage) / name
                    changes.append((relative, info))
    for relative, prior in changes:
        path = stage / relative
        if any(p.is_symlink() for p in (path, *path.parents)):
            raise ValueError("Runtime path changed")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if ((info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_nlink)
                    != (prior.st_dev, prior.st_ino, prior.st_mode, prior.st_uid, prior.st_nlink)):
                raise ValueError("Runtime file changed before normalization")
            os.fchmod(fd, stat.S_IMODE(info.st_mode) & ~0o022)
        finally:
            os.close(fd)
    print(f"Normalized {len(changes)} private UV runtime file modes")


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("Usage: normalize-build-runtime-modes.py STAGE")
        normalize(sys.argv[1])
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(65)
