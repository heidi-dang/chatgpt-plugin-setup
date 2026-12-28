"""Real privileged CLI SIGKILL/resume, disposable GitHub-hosted runner only."""
import os
from pathlib import Path
import select
import subprocess
import sys

CHILD = """
import os, runpy, signal, sys
cli, ready, *args = sys.argv[1:]
module = runpy.run_path(cli)
installer = module["core"]["Installer"]
def fault(point):
    if point == "recorded:database":
        os.write(int(ready), b"R")
        while True:
            signal.pause()
def instrument(state, manifest, adapters):
    return installer(state, manifest, adapters, fault)
module["core"]["Installer"] = instrument
sys.argv = [cli, "fresh", *args]
module["main"]()
"""


def run_cli(cli, mode, args):
    return subprocess.run(["/bin/bash", cli, "--development-installer", mode, *args],
                          capture_output=True, text=True, timeout=300)


def token_identity():
    # Read the credential only as its owner; never print the value or hash.
    code = """import hashlib, os, stat
fd = os.open("/var/lib/cptr/data/oneclick-bootstrap.env", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
with os.fdopen(fd, "rb") as stream:
    s = os.fstat(stream.fileno())
    assert stat.S_ISREG(s.st_mode) and s.st_uid == os.getuid() and s.st_nlink == 1 and not s.st_mode & 0o077
    print(s.st_dev, s.st_ino, hashlib.sha256(stream.read()).hexdigest())
"""
    return subprocess.check_output(["runuser", "-u", "cptr", "--", sys.executable, "-I", "-c", code], timeout=15)


def main():
    if os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true" or len(sys.argv) != 6:
        raise SystemExit("Disposable privileged CI host required")
    cli, *args = sys.argv[1:]
    journal = Path("/var/lib/cptr-oneclick/installer.json")
    assert args[0] == "/opt/cptr/releases/ci-runtime"
    assert not journal.exists() and not journal.is_symlink()
    read_fd, write_fd = os.pipe()
    try:
        adapter = str(Path(cli).parent / "oneclick" / "installer-resource-adapters.py")
        with subprocess.Popen([sys.executable, "-I", "-c", CHILD, adapter, str(write_fd), *args],
                              pass_fds=(write_fd,)) as child:
            os.close(write_fd)
            write_fd = None
            try:
                assert select.select([read_fd], [], [], 300)[0], "No durable database checkpoint"
                assert os.read(read_fd, 1) == b"R", "Installer exited before checkpoint"
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=15)
            assert child.returncode == -9, child.returncode
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)
    assert journal.is_file()
    before = journal.read_bytes()
    identity = token_identity()
    result = run_cli(cli, "status", args)
    assert result.returncode == 0 and result.stdout.strip() == "applying", result.stderr
    result = run_cli(cli, "verify", args)
    assert result.returncode != 0 and "not committed" in result.stderr, result.stderr
    assert journal.read_bytes() == before
    result = run_cli(cli, "resume", args)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == "committed"
    assert token_identity() == identity, "Bootstrap identity changed during resume"
    result = run_cli(cli, "verify", args)
    assert result.returncode == 0, result.stderr
    assert token_identity() == identity
    print("Real privileged installer SIGKILL after database checkpoint, resume and identity preservation passed")


if __name__ == "__main__":
    main()
