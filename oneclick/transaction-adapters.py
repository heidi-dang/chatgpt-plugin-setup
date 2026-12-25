"""Isolated development bundle adapter; never installs host units or live data."""
import argparse
import importlib.util
import os
from pathlib import Path
import stat

spec = importlib.util.spec_from_file_location("coordinator", Path(__file__).with_name("transaction-coordinator.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

NAMES = ("backend.env", "mcp.env", "cptr-backend.service", "cptr-mcp.service")

def install(root, bundle):
    root, bundle = Path(root).absolute(), Path(bundle).absolute()
    if os.geteuid() == 0:
        raise ValueError('Isolated installer requires non-root owner')
    mod.rb.inspect_directory(root, os.geteuid())
    if root == bundle or root in bundle.parents or bundle in root.parents:
        raise ValueError('Bundle and workspace must be separate')
    mod.rb.inspect_directory(bundle, os.geteuid())
    payloads = {}
    for name in NAMES:
        fd = os.open(bundle / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                raise ValueError("Untrusted isolated bundle file")
            payloads[name] = stream.read(1048577)
            if len(payloads[name]) > 1048576:
                raise ValueError("Oversized isolated bundle file")
    return mod.Coordinator(root, NAMES).begin(payloads)

def recover(root):
    return mod.Coordinator(root, NAMES).recover()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--bundle")
    mode.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    print(recover(args.workspace) if args.recover else install(args.workspace, args.bundle))
