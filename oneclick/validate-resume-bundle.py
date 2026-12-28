"""Validate a previously prepared bundle before retrying local installation."""
import pathlib
import stat
import sys
import hmac
import os
import re
import importlib.util
spec = importlib.util.spec_from_file_location("bundle_integrity", pathlib.Path(__file__).with_name("bundle_integrity.py"))
integrity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(integrity)
node_spec = importlib.util.spec_from_file_location("node_runtime", pathlib.Path(__file__).with_name("node_runtime.py"))
node_runtime = importlib.util.module_from_spec(node_spec)
node_spec.loader.exec_module(node_runtime)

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
    # Bind executable port to the sealed MCP backend URL, never to a
    # hardcoded port that may be occupied on an existing Ubuntu machine.
    fields = [line.decode('ascii') for line in env.read_bytes().splitlines()]
    urls = [line.split('=', 1)[1] for line in fields if line.startswith('CPTR_BASE_URL=')]
    ports = [line.split('=', 1)[1] for line in fields if line.startswith('PORT=')]
    hosts = [line.split('=', 1)[1] for line in fields if line.startswith('HOST=')]
    if len(urls) != 1 or len(ports) != 1 or hosts != ['127.0.0.1']:
        raise ValueError('Missing or ambiguous port binding in recovery bundle')
    match = re.fullmatch(r'http://127\.0\.0\.1:([0-9]{4,5})', urls[0])
    if (not match or not 1024 <= int(match.group(1)) <= 65535
            or not ports[0].isdecimal() or not 1024 <= int(ports[0]) <= 65535
            or int(match.group(1)) == int(ports[0])):
        raise ValueError('Invalid recovery bundle port binding')
    backend_port = int(match.group(1))
    node = str(node_runtime.resolve_node_runtime())
    for name, executable in (("cptr-backend", "computer/.venv/bin/cptr"), ("cptr-mcp", "plugin/dist/server/index.js")):
        unit = (bundle / "units" / (name + ".service")).read_text()
        expected = ("ExecStart=" + str(release / executable) + f" run --host 127.0.0.1 --port {backend_port} --headless" if name == "cptr-backend" else "ExecStart=" + node + " " + str(release / executable))
        if [line for line in unit.splitlines() if line.strip().startswith("ExecStart=")] != [expected]:
            raise ValueError("Recovery release mismatch")

if __name__ == "__main__":
    validate(pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]))
