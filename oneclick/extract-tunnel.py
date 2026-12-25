"""Extract only the expected tunnel executable from a verified release ZIP."""
import os
import shutil
import stat
import sys
import zipfile
from pathlib import Path


def extract(archive, destination):
    destination = Path(destination)
    with zipfile.ZipFile(archive) as bundle:
        candidates = [i for i in bundle.infolist()
                      if i.filename.rsplit("/", 1)[-1] == "tunnel-client"]
        if len(candidates) != 1:
            raise ValueError("Expected exactly one tunnel-client executable")
        entry = candidates[0]
        mode = entry.external_attr >> 16
        if stat.S_IFMT(mode) not in (0, stat.S_IFREG) or not 0 < entry.file_size <= 300 * 1024 * 1024:
            raise ValueError("Invalid executable archive member")
        # Never use archive member paths as filesystem destinations.
        with bundle.open(entry) as source:
            fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o700)
            try:
                with os.fdopen(fd, "wb") as target:
                    shutil.copyfileobj(source, target)
                    target.flush()
                    os.fsync(target.fileno())
            except BaseException:
                destination.unlink()
                raise


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: extract-tunnel.py VERIFIED_ZIP NEW_EXECUTABLE")
    extract(*sys.argv[1:])
