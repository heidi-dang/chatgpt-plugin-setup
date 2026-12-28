"""Fail-closed, durable removal of an owned toolchain staging directory."""
import os
import pathlib
import re
import shutil
import stat
import sys

PREFIX = ".cptr-toolchain."

def mounts():
    """Read all mount points; inability to enumerate is a hard failure."""
    result = []
    with open("/proc/self/mountinfo", encoding="utf-8") as stream:
        for line in stream:
            fields = line.split()
            if len(fields) < 5:
                raise ValueError("incomplete mount table")
            result.append(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4]))
    if not result:
        raise ValueError("empty mount table")
    return result

def cleanup(stage, expected_identity, uid):
    stage = pathlib.Path(stage)
    if (not stage.is_absolute() or not stage.name.startswith(PREFIX)
            or len(stage.name) <= len(PREFIX)):
        raise ValueError("invalid staging path")
    parent = stage.parent
    # Do not allow symlink ancestors or a writable/foreign parent.
    parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        p = os.fstat(parent_fd)
        if p.st_uid != uid or p.st_mode & 0o022:
            raise ValueError("unsafe staging parent")
        s = stage.lstat()
        identity = f"{s.st_dev}:{s.st_ino}"
        if (not stat.S_ISDIR(s.st_mode) or s.st_uid != uid
                or stat.S_IMODE(s.st_mode) != 0o700
                or identity != expected_identity):
            raise ValueError("staging ownership/identity changed")
        stage_name = str(stage)
        if any(m == stage_name or m.startswith(stage_name + "/") for m in mounts()):
            raise ValueError("staging mount present; refusing removal")
        if not shutil.rmtree.avoids_symlink_attacks:
            raise ValueError("safe recursive removal unavailable")
        for root, dirs, files in os.walk(stage, followlinks=False):
            for name in [*dirs, *files]:
                if (pathlib.Path(root) / name).lstat().st_uid != uid:
                    raise ValueError("foreign staging entry")
        # rmtree uses fd-relative operations and rejects directory symlink swaps.
        # Fsync the parent even if partial deletion failed; never suppress an error.
        try:
            shutil.rmtree(stage)
        finally:
            os.fsync(parent_fd)
    finally:
        os.close(parent_fd)

if __name__ == "__main__":
    try:
        if (os.geteuid() != 0 or len(sys.argv) != 3
                or pathlib.Path(sys.argv[1]).parent != pathlib.Path("/opt")):
            raise ValueError("root and /opt staging required")
        import runpy
        global_lock = runpy.run_path(str(pathlib.Path(__file__).resolve().with_name("global-installer-lock.py")))
        with global_lock["locked"]():
            cleanup(sys.argv[1], sys.argv[2], 0)
    except (OSError, ValueError) as exc:
        print(f"Toolchain staging cleanup failed: {exc}", file=sys.stderr)
        sys.exit(1)
