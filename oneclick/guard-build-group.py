"""Own a dedicated build session; report outcome before final group cleanup."""
import os
import select
import signal
import subprocess
import sys
import time


def run(control, result, command):
    if os.getpid() != os.getpgrp() or os.getpid() != os.getsid(0):
        raise RuntimeError("guardian requires a dedicated session")
    for fd in (control, result):
        os.set_inheritable(fd, False)
    stopped = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda n, f: stopped.append(n))
    poll = select.poll()
    poll.register(control, select.POLLIN | select.POLLHUP | select.POLLERR)
    child = None
    rc = 125
    try:
        # Wait for the supervisor's explicit GO byte after it has durably
        # recorded our process identity. EOF means the supervisor died before
        # release, so no worker is ever started in that window.
        go = b""
        while not stopped:
            try:
                go = os.read(control, 1)
                break
            except InterruptedError:
                continue
            except OSError:
                break
        if go == b"G" and not stopped:
            child = subprocess.Popen(command, close_fds=True)
            while not stopped and not poll.poll(100):
                if child.poll() is not None:
                    rc = child.returncode
                    rc = rc if rc >= 0 else 128 - rc
                    break
    finally:
        os.close(control)
        if child is not None:
            os.killpg(os.getpgrp(), signal.SIGTERM)
            time.sleep(0.5)
        try:
            os.write(result, str(rc).encode("ascii"))
        except BrokenPipeError:
            pass
        finally:
            os.close(result)
            if child is not None:
                os.killpg(os.getpgrp(), signal.SIGKILL)
    return rc


if __name__ == "__main__":
    raise SystemExit(run(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3:]))
