"""Root-controlled toolchain provenance, published inside the atomic tree."""
import ctypes
import errno
import fcntl
import hashlib
import json
import os
import pathlib
import stat
import sys

MARK = ".cptr-provenance.json"

def snapshot(root, uid):
    root = pathlib.Path(root)
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("invalid toolchain root")
    records = {}
    for p in [root, *sorted(root.rglob("*"))]:
        name = str(p.relative_to(root))
        s = p.lstat()
        if s.st_uid != uid:
            raise ValueError("foreign toolchain owner")
        if name == MARK:
            if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or stat.S_IMODE(s.st_mode) != 0o600:
                raise ValueError("unsafe provenance")
            continue
        if stat.S_ISLNK(s.st_mode):
            target = os.readlink(p)
            if os.path.isabs(target) or not p.resolve().is_relative_to(root.resolve()):
                raise ValueError("unsafe toolchain link")
            records[name] = ["link", target]
        elif s.st_mode & 0o7022:
            raise ValueError("unsafe toolchain permissions")
        elif stat.S_ISDIR(s.st_mode):
            records[name] = ["dir", stat.S_IMODE(s.st_mode)]
        elif stat.S_ISREG(s.st_mode) and s.st_nlink == 1:
            with p.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else digest_stream(stream)
            records[name] = ["file", stat.S_IMODE(s.st_mode), digest]
        else:
            raise ValueError("unsupported toolchain resource")
    if records.get(".", [None])[0] != "dir":
        raise ValueError("invalid toolchain root")
    return records

def digest_stream(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1048576), b""):
        h.update(chunk)
    return h.hexdigest()

def sync_dir(p):
    fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def publish_noreplace(source, target):
    """Linux atomic no-replace publication with durable parent update."""
    source, target = pathlib.Path(source), pathlib.Path(target)
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise ValueError("renameat2 is required for atomic no-replace publication")
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    if renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1):
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            raise FileExistsError(code, "toolchain destination already exists", str(target))
        raise OSError(code, os.strerror(code), str(target))
    sync_dir(target.parent)
    if source.parent != target.parent:
        sync_dir(source.parent)


def seal(root, approved, uid):
    root = pathlib.Path(root)
    records = snapshot(root, uid)
    for name, entry in records.items():
        if entry[0] == "file":
            with (root / name).open("rb") as stream:
                os.fsync(stream.fileno())
    with (root / MARK).open("x") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump({"approved": approved, "tree": records}, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    for name, entry in reversed(list(records.items())):
        if entry[0] == "dir":
            sync_dir(root / name)

def verify(root, approved, uid):
    root = pathlib.Path(root)
    records = snapshot(root, uid)
    with (root / MARK).open() as stream:
        manifest = json.load(stream)
    if manifest != {"approved": approved, "tree": records}:
        raise ValueError("toolchain provenance mismatch")
    return records

def recover(root, approved, uid):
    """Validate and re-establish durability before adopting a published tree."""
    root = pathlib.Path(root)
    records = verify(root, approved, uid)
    for name, entry in records.items():
        if entry[0] == "file":
            with (root / name).open("rb") as stream:
                os.fsync(stream.fileno())
    with (root / MARK).open("rb") as stream:
        os.fsync(stream.fileno())
    for name, entry in reversed(list(records.items())):
        if entry[0] == "dir":
            sync_dir(root / name)
    sync_dir(root.parent)


def lock(path, uid):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        validate_lock(fd, path, uid)
        return fd
    except BaseException:
        os.close(fd)
        raise

def validate_lock(fd, path, uid):
    s, named = os.fstat(fd), os.lstat(path)
    if (not stat.S_ISREG(s.st_mode) or s.st_uid != uid or s.st_nlink != 1
            or stat.S_IMODE(s.st_mode) != 0o600
            or (s.st_dev, s.st_ino) != (named.st_dev, named.st_ino)):
        raise ValueError("unsafe toolchain lock")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

def cli(global_fd, lock_key):
    action, path, *approved = sys.argv[1:]

    if action == "locked-install":
        fd = lock(path, 0)
        import subprocess
        try:
            sys.exit(subprocess.call(["/bin/bash", *approved], pass_fds=(global_fd, fd), env={**os.environ, lock_key: str(global_fd), "CPTR_TOOLCHAIN_LOCK_FD": str(fd)}))
        finally:
            os.close(fd)
    elif action == "check-lock":
        validate_lock(int(approved[0]), path, 0)
    elif action == "seal":
        seal(path, approved, 0)
    elif action == "verify":
        verify(path, approved, 0)
    elif action == "recover":
        recover(path, approved, 0)
    elif action == "sync":
        sync_dir(path)
    elif action == "publish":
        if len(approved) != 1:
            raise ValueError("publish requires source and target")
        publish_noreplace(path, approved[0])
    else:
        raise ValueError("unknown action")


if __name__ == "__main__":
    try:
        if os.geteuid() != 0:
            raise ValueError("root required")
        import runpy
        global_lock = runpy.run_path(str(pathlib.Path(__file__).resolve().with_name("global-installer-lock.py")))
        with global_lock["locked"]() as global_fd:
            cli(global_fd, global_lock["KEY"])
    except BlockingIOError:
        sys.exit(75)
    except (OSError, ValueError, RuntimeError):
        sys.exit("Toolchain provenance validation failed")
