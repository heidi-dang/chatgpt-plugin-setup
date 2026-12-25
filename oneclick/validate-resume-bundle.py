"""Validate a previously prepared bundle before retrying local installation."""
import pathlib
import stat
import sys
import hmac

def validate(release, token, uid=0):
    bundle = release / "bundle"
    for p in (bundle, *bundle.rglob("*")):
        s = p.lstat()
        if s.st_uid != uid or s.st_mode & 0o022 or not (stat.S_ISREG(s.st_mode) or stat.S_ISDIR(s.st_mode)):
            raise ValueError("Untrusted recovery bundle")
    env = bundle / "mcp.env"
    if env.stat().st_mode & 0o077:
        raise ValueError("Insecure recovery credentials")
    lines = [line for line in env.read_bytes().splitlines() if line.startswith(b"CPTR_API_TOKEN=")]
    if len(lines) != 1 or not hmac.compare_digest(lines[0]+b"\n", token.read_bytes()):
        raise ValueError("Recovery credential mismatch")
    for name, executable in (("cptr-backend", "computer/.venv/bin/cptr"), ("cptr-mcp", "plugin/dist/server/index.js")):
        unit = (bundle / "units" / (name + ".service")).read_text()
        if str(release / executable) not in unit:
            raise ValueError("Recovery release mismatch")

if __name__ == "__main__":
    validate(pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]))
