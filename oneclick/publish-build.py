"""Publish a completed build only after durable marker synchronization."""
import ctypes
import os
import stat
import sys

def rename_noreplace(fd, source, target):
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(fd, os.fsencode(source), fd, os.fsencode(target), 1):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))

def publish(stage):
    fd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        marker = os.open("build-complete.pending", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            info = os.fstat(marker)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022 or info.st_nlink != 1:
                raise ValueError("invalid marker")
            os.fsync(marker)
            rename_noreplace(fd, "build-complete.pending", "build-complete")
            try:
                published = os.stat("build-complete", dir_fd=fd, follow_symlinks=False)
                if (published.st_dev, published.st_ino) != (info.st_dev, info.st_ino):
                    raise ValueError("publication inode changed")
                if published.st_nlink != 1:
                    raise ValueError("invalid marker link count")
                os.fsync(fd)
            except (OSError, ValueError):
                rename_noreplace(fd, "build-complete", "build-complete.pending")
                os.fsync(fd)
                raise
        finally:
            os.close(marker)
    finally:
        os.close(fd)

if __name__ == "__main__":
    publish(sys.argv[1])