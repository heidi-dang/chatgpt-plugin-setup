"""Unprivileged content-addressed artifact cache primitive.

Expected digest and size must originate from an independently authenticated manifest.
This module does not authorize installation or establish release trust.
"""
import hashlib
import os
import re
import stat
import uuid

def verify(stream, digest, size):
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Invalid artifact digest")
    if type(size) is not int or size < 0:
        raise ValueError("Invalid artifact size")
    h = hashlib.sha256()
    count = 0
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        count += len(block)
        if count > size:
            raise ValueError("Artifact exceeds declared size")
        h.update(block)
    if count != size or h.hexdigest() != digest:
        raise ValueError("Artifact integrity mismatch")

def acquire(directory, source, digest, size, *, _directory_fd=None):
    """Copy a local artifact into a private cache; return verified open fd and hit."""
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Invalid artifact digest")
    if type(size) is not int or size < 0:
        raise ValueError("Invalid artifact size")
    dfd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    if _directory_fd is not None:
        try:
            actual, reserved = os.fstat(dfd), os.fstat(_directory_fd)
            if (actual.st_dev, actual.st_ino) != (reserved.st_dev, reserved.st_ino):
                raise ValueError("Cache reservation directory changed")
        except BaseException:
            os.close(dfd)
            raise
    def checked():
        fd = os.open(digest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o222 or info.st_nlink != 1:
                raise ValueError("Unsafe cache entry")
            with os.fdopen(os.dup(fd), "rb") as stream:
                verify(stream, digest, size)
            os.lseek(fd, 0, os.SEEK_SET)
            named = os.stat(directory, follow_symlinks=False)
            opened = os.fstat(dfd)
            if (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):
                raise ValueError("Cache directory changed during verification")
            return fd
        except BaseException:
            os.close(fd)
            raise
    try:
        info = os.fstat(dfd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("Cache directory must be private")
        try:
            return checked(), True
        except FileNotFoundError:
            pass
        if source is None:
            raise FileNotFoundError(digest)
        space = os.fstatvfs(dfd)
        if space.f_bavail * space.f_frsize < size:
            raise ValueError("Insufficient cache disk space")
        name = ".incoming-" + uuid.uuid4().hex
        temporary = name
        fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
        try:
            with os.fdopen(fd, "w+b") as out:
                remaining = size
                while remaining:
                    block = source.read(min(remaining, 1024 * 1024))
                    if not block:
                        break
                    out.write(block)
                    remaining -= len(block)
                if source.read(1):
                    raise ValueError("Artifact exceeds declared size")
                out.seek(0)
                verify(out, digest, size)
                os.fchmod(out.fileno(), 0o400)
                os.fsync(out.fileno())
            # Linux renameat2 atomically publishes without overwriting or deleting existing data.
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.renameat2(dfd, os.fsencode(name), dfd, os.fsencode(digest), 1) != 0:
                error = ctypes.get_errno()
                if error == 17:  # EEXIST: independently verify the winning publication.
                    return checked(), False
                raise OSError(error, os.strerror(error))
            temporary = None
            os.fsync(dfd)
            return checked(), False
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary, dir_fd=dfd)
                except FileNotFoundError:
                    pass
    finally:
        os.close(dfd)
