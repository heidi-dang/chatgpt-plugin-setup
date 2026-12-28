#!/usr/bin/env python3
"""Fail-closed cleanup of stale root-owned installer token staging."""
import os
from pathlib import Path
import stat
import sys

STATE = Path("/var/lib/cptr-oneclick")


def cleanup(state=STATE, uid=0):
    state = Path(state)
    state_fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(state_fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid
                or stat.S_IMODE(info.st_mode) != 0o700):
            raise ValueError("Untrusted token staging parent")
        for name in sorted(os.listdir(state_fd)):
            if not name.startswith("token."):
                continue
            entry = os.stat(name, dir_fd=state_fd, follow_symlinks=False)
            if (not stat.S_ISDIR(entry.st_mode) or entry.st_uid != uid
                    or stat.S_IMODE(entry.st_mode) != 0o700):
                raise ValueError("Untrusted token staging directory")
            dir_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                             dir_fd=state_fd)
            try:
                children = sorted(os.listdir(dir_fd))
                if children not in ([], ["token"]):
                    raise ValueError("Unexpected token staging contents")
                if children:
                    token = os.stat("token", dir_fd=dir_fd, follow_symlinks=False)
                    if (not stat.S_ISREG(token.st_mode) or token.st_uid != uid
                            or stat.S_IMODE(token.st_mode) != 0o600
                            or token.st_nlink != 1):
                        raise ValueError("Untrusted staged token")
                    os.unlink("token", dir_fd=dir_fd)
                    os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
            os.rmdir(name, dir_fd=state_fd)
        os.fsync(state_fd)
    finally:
        os.close(state_fd)


if __name__ == "__main__":
    if os.geteuid() != 0:
        raise SystemExit(77)
    try:
        cleanup()
    except (OSError, ValueError) as error:
        print(f"Token staging cleanup failed: {error}", file=sys.stderr)
        raise SystemExit(65) from None
