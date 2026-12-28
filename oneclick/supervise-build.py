#!/usr/bin/env python3
"""Run a build in a dedicated process group and durably record its outcome."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import tempfile
import sys
import time


def _cleanup_status_temps(path):
    # A SIGKILL during an earlier atomic status write can leave a private temp
    # file in the delegated release parent. Remove only exact private temps
    # owned by this builder so the parent remains sealable on a later attempt.
    prefix = "." + path.name + ".tmp-"
    parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in os.listdir(parent_fd):
            if not name.startswith(prefix):
                continue
            info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                raise RuntimeError("Untrusted stale status temporary file")
            os.unlink(name, dir_fd=parent_fd)
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)


def record(path, result):
    _cleanup_status_temps(path)
    with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, prefix="." + path.name + ".tmp-",
            delete=False) as stream:
        json.dump(result, stream)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
        temporary = stream.name
    try:
        os.replace(temporary, path)
    except BaseException:
        try:
            info = os.lstat(temporary)
            if (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                    and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600):
                os.unlink(temporary)
        except OSError:
            pass
        raise
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def process_identity(pid):
    # /proc stat comm may contain spaces or closing parentheses.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return {"pid": pid, "start_ticks": int(fields[19]),
            "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}


def run(path, timeout, command):
    # Reserve the status path exclusively; never overwrite an earlier run.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    record(path, {"state": "starting",
                  "supervisor": process_identity(os.getpid())})
    interrupted = []
    def stop(signum, frame):
        interrupted.append(signum)
    previous = {s: signal.signal(s, stop) for s in (signal.SIGTERM, signal.SIGINT)}
    child = None
    control_read, control_write = os.pipe()
    result_read, result_write = os.pipe()
    rc = 125
    reason = "launch_error"
    try:
        child = subprocess.Popen(
            [sys.executable, "-I", str(Path(__file__).with_name("guard-build-group.py")),
             str(control_read), str(result_write), *command],
            start_new_session=True, pass_fds=(control_read, result_write))
        os.close(control_read)
        control_read = None
        os.close(result_write)
        result_write = None
        record(path, {"state": "running", "pid": child.pid,
                      "supervisor": process_identity(os.getpid()),
                      "guardian": process_identity(child.pid)})
        try:
            os.write(control_write, b"G")
        except OSError:
            pass
        deadline = time.monotonic() + timeout
        while child.poll() is None and not interrupted and time.monotonic() < deadline:
            time.sleep(0.1)
        if interrupted:
            rc, reason = 128 + interrupted[0], "interrupted"
        elif child.poll() is None:
            rc, reason = 124, "timeout"
        else:
            payload = os.read(result_read, 16)
            if child.returncode == -signal.SIGKILL and payload.isdigit() and 0 <= int(payload) <= 255:
                rc, reason = int(payload), "exited"
            else:
                rc, reason = 125, "guardian_error"
    finally:
        state = "finished"
        try:
            try:
                os.close(control_write)
            except OSError:
                rc, reason, state = 125, "cleanup_error", "cleanup_failed"
            if child is not None:
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    rc, reason, state = 125, "cleanup_timeout", "cleanup_failed"
                except OSError:
                    rc, reason, state = 125, "cleanup_error", "cleanup_failed"
            for fd in (control_read, result_write, result_read):
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        rc, reason, state = 125, "cleanup_error", "cleanup_failed"
            record(path, {"state": state, "exit_code": rc, "reason": reason})
        finally:
            for s, handler in previous.items():
                signal.signal(s, handler)
    return rc


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wrapper-pid", type=int)
    parser.add_argument("status", type=Path)
    parser.add_argument("timeout", type=int)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.timeout <= 0 or not args.command:
        parser.error("positive timeout and command required")
    if args.wrapper_pid is not None:
        # Arm before checking identity: covers death before and during setup.
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "PR_SET_PDEATHSIG")
        if os.getppid() != args.wrapper_pid:
            raise SystemExit(125)
    raise SystemExit(run(args.status, args.timeout, args.command))
