#!/usr/bin/env bash
set -euo pipefail
# Verify the private copy before publishing it atomically, without replacement.
[[ $# == 3 ]] || exit 64
[[ "$2" =~ ^[0-9a-f]{64}$ ]] || exit 65
[[ ! -e "$3" && ! -L "$3" ]] || exit 73
python3 -I - "$1" "$2" "$3" <<'PY'
import hashlib, os, stat, sys, tempfile
source, expected, destination = sys.argv[1:]
parent = os.path.dirname(os.path.abspath(destination))
fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
with os.fdopen(fd, "rb") as src:
    if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
        raise SystemExit(66)
    with tempfile.TemporaryDirectory(prefix=".verified-", dir=parent) as tmp:
        path = os.path.join(tmp, "payload")
        digest = hashlib.sha256()
        with open(path, "xb") as out:
            os.fchmod(out.fileno(), 0o700)
            while True:
                block = src.read(1024*1024)
                if not block:
                    break
                out.write(block)
                digest.update(block)
            out.flush()
            os.fsync(out.fileno())
        if digest.hexdigest() != expected:
            raise SystemExit("Artifact digest mismatch")
        os.link(path, destination, follow_symlinks=False)
        dirfd = os.open(parent, os.O_DIRECTORY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
PY
echo 'Copied artifact digest verified; publisher provenance must be established separately.'
