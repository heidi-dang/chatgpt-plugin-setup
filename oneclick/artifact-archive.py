"""Deterministic regular-file archives for private, unprivileged staging."""
import gzip
import os
from pathlib import Path, PurePosixPath
import stat
import tarfile

def pack(root, output):
    root = Path(root)
    with open(output, "xb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz, tarfile.open(fileobj=gz, mode="w|", format=tarfile.PAX_FORMAT) as tar:
        for p in sorted(root.rglob("*")):
            info = p.lstat()
            entry = tarfile.TarInfo(p.relative_to(root).as_posix())
            entry.mode = 0o755 if info.st_mode & 0o111 else 0o644
            if stat.S_ISDIR(info.st_mode):
                entry.type = tarfile.DIRTYPE
                entry.mode = 0o755
                tar.addfile(entry)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as stream:
                    actual = os.fstat(stream.fileno())
                    if not stat.S_ISREG(actual.st_mode) or actual.st_nlink != 1 or actual.st_ino != info.st_ino or actual.st_dev != info.st_dev:
                        raise ValueError("Source changed")
                    entry.size = actual.st_size
                    tar.addfile(entry, stream)
            else:
                raise ValueError("Unsupported source entry")

def extract(stream, destination, max_bytes, max_entries=100000):
    """Extract into a new private directory; never activate partial output."""
    destination = Path(destination)
    destination.mkdir(mode=0o700)
    seen = set()
    total = 0
    root_fd = os.open(destination, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        return _extract_at(stream, root_fd, max_bytes, max_entries)
    finally:
        os.close(root_fd)

def _extract_at(stream, root_fd, max_bytes, max_entries):
    seen = set()
    materialized = set()
    total = 0
    with tarfile.open(fileobj=stream, mode="r|gz") as tar:
        for entry in tar:
            name = entry.name
            parts = name.split("/")
            if any(p in ("", ".", "..") for p in parts) or "\\" in name or name in seen:
                raise ValueError("Unsafe or duplicate archive path")
            seen.add(name)
            if len(os.fsencode(name)) >= 4096 or len(parts) > max_entries or entry.size < 0:
                raise ValueError("Archive limit exceeded")
            # Every implicit parent consumes an inode just like a tar header.
            # Check before creating anything for this member, while allowing
            # later explicit directory headers for an already counted parent.
            prefix = ""
            for part in parts:
                prefix = f"{prefix}/{part}" if prefix else part
                materialized.add(prefix)
                if len(materialized) > max_entries:
                    raise ValueError("Archive limit exceeded")
            if not (entry.isdir() or entry.isreg()) or entry.mode & 0o7000 or entry.sparse:
                raise ValueError("Unsupported archive entry")
            total += entry.size
            if total > max_bytes:
                raise ValueError("Archive expansion limit exceeded")
            parent = os.dup(root_fd)
            try:
                for part in parts[:-1] if entry.isreg() else parts:
                    try:
                        os.mkdir(part, 0o700, dir_fd=parent)
                    except FileExistsError:
                        pass
                    child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                    os.fsync(parent)
                    os.close(parent)
                    parent = child
                if entry.isreg():
                    source = tar.extractfile(entry)
                    fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
                    with os.fdopen(fd, "wb") as out:
                        remaining = entry.size
                        while remaining:
                            block = source.read(min(remaining, 1024*1024))
                            if not block:
                                raise ValueError("Truncated archive")
                            out.write(block)
                            remaining -= len(block)
                        os.fchmod(out.fileno(), 0o700 if entry.mode & 0o111 else 0o600)
                        out.flush()
                        os.fsync(out.fileno())
                os.fsync(parent)
            finally:
                os.close(parent)
    return total
