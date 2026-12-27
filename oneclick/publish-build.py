"""Publish a completed build only after durable marker synchronization."""
import os
import stat
import sys

def publish(stage):
    fd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        marker = os.open("build-complete.pending", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            info = os.fstat(marker)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise ValueError("invalid marker")
            os.fsync(marker)
            os.link("build-complete.pending", "build-complete", src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            try:
                published = os.stat("build-complete", dir_fd=fd, follow_symlinks=False)
                if (published.st_dev, published.st_ino) != (info.st_dev, info.st_ino):
                    raise ValueError("publication inode changed")
                os.fsync(fd)
            except (OSError, ValueError):
                os.unlink("build-complete", dir_fd=fd)
                os.fsync(fd)
                raise
        finally:
            os.close(marker)
    finally:
        os.close(fd)

if __name__ == "__main__":
    publish(sys.argv[1])
