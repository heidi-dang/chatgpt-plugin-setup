"""Global lock for privileged installer entry points."""
import contextlib
import fcntl
import os
from pathlib import Path
import stat
import subprocess
import sys

KEY = "CPTR_INSTALLER_LOCK_FD"
LOCK = Path("/var/lib/.cptr-installer.lock")


def validate(fd, path):
    info = os.fstat(fd)
    named = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or (info.st_dev, info.st_ino) != (named.st_dev, named.st_ino):
        raise ValueError("Untrusted global installer lock")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextlib.contextmanager
def locked(path=LOCK):
    path = Path(path)
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid() or parent.st_mode & 0o022:
        raise ValueError("Untrusted lock parent")
    inherited = os.environ.get(KEY)
    fd = int(inherited) if inherited is not None else os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        validate(fd, path)
        yield fd
    finally:
        if inherited is None:
            os.close(fd)


def run(args, path=LOCK):
    with locked(path) as fd:
        return subprocess.call(args, pass_fds=(fd,), env={**os.environ, KEY: str(fd)})


if __name__ == "__main__":
    if os.geteuid() != 0:
        sys.exit(77)
    try:
        if len(sys.argv) < 3 or sys.argv[1] != "run":
            sys.exit(64)
        sys.exit(run(sys.argv[2:]))
    except BlockingIOError:
        sys.exit(75)
    except (OSError, ValueError):
        sys.exit(65)
