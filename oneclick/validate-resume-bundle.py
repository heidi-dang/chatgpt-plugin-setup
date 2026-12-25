"""Validate a previously prepared bundle before retrying local installation."""
import pathlib
import stat
import sys
import hmac
import os
import importlib.util
spec = importlib.util.spec_from_file_location("bundle_integrity", pathlib.Path(__file__).with_name("bundle_integrity.py"))
integrity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(integrity)

def validate(release, token, uid=0):
    bundle = release / "bundle"
    if bundle.is_symlink() or not bundle.is_dir():
        raise ValueError("Recovery bundle must be an existing directory")
    for p in (bundle, *bundle.rglob("*")):
        s = p.lstat()
        if s.st_uid != uid or s.st_mode & 0o022 or not (stat.S_ISREG(s.st_mode) or stat.S_ISDIR(s.st_mode)):
            raise ValueError("Untrusted recovery bundle")
    integrity.verify(release, bundle, uid)
    env = bundle / "mcp.env"
    if env.stat().st_mode & 0o077:
        raise ValueError("Insecure recovery credentials")
    if token.is_symlink() or not token.is_file():
        raise ValueError("Unsafe recovery token")
    lines = [line for line in env.read_bytes().splitlines() if line.startswith(b"CPTR_API_TOKEN=")]
    if len(lines) != 1 or not hmac.compare_digest(lines[0]+b"\n", token.read_bytes()):
        raise ValueError("Recovery credential mismatch")
    node = ("/opt/cptr-toolchain/bin/node" if pathlib.Path("/opt/cptr-toolchain/bin/node").is_file() else "/usr/bin/node")
    if os.environ.get("CPTR_ONECLICK_CI") == "true" and os.environ.get("GITHUB_ACTIONS") == "true":
        candidate = os.environ.get("CPTR_NODE_RUNTIME")
        if candidate:
            if not pathlib.Path(candidate).is_absolute() or not os.access(candidate, os.X_OK):
                raise ValueError("Invalid CI Node runtime")
            node = candidate
    for name, executable in (("cptr-backend", "computer/.venv/bin/cptr"), ("cptr-mcp", "plugin/dist/server/index.js")):
        unit = (bundle / "units" / (name + ".service")).read_text()
        expected = ("ExecStart=" + str(release / executable) + " run --host 127.0.0.1 --port 8000 --headless" if name == "cptr-backend" else "ExecStart=" + node + " " + str(release / executable))
        if [line for line in unit.splitlines() if line.strip().startswith("ExecStart=")] != [expected]:
            raise ValueError("Recovery release mismatch")

if __name__ == "__main__":
    validate(pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]))
