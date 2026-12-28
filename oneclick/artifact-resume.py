"""Range acquisition into a private persistent partial file.
Only the final authenticated digest authorizes cache publication.
"""
import fcntl
import http.client
import json
import os
import re
import signal
import selectors
import ctypes
import contextlib
import ssl
import stat
import subprocess
import sys
import time
import urllib.request

# Preserve a true monotonic clock reference for parent-side hard deadlines.
# Tests may patch time.monotonic to exercise in-transfer deadline checks while
# the parent still guarantees a hard wall of termination.
_TRUE_MONOTONIC = time.monotonic
_STATUS_LIMIT = 16384

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Artifact redirects forbidden")

def _default_opener():
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        NoRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )

def _validate_artifact_url(url):
    from urllib.parse import urlsplit
    if not isinstance(url, str):
        raise ValueError("Invalid artifact URL")
    if any(ord(char) <= 0x20 or ord(char) == 0x7f for char in url) or "#" in url:
        raise ValueError("Invalid artifact URL")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("Invalid artifact URL")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid artifact URL") from exc
    if port == 0:
        raise ValueError("Invalid artifact URL")
    return parsed

def _strong_etag(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if (not value or len(value) > 512 or value.startswith("W/")
            or value[0:1] != '"' or value[-1:] != '"'):
        return None
    if any(ord(char) < 0x21 or ord(char) > 0x7e or char == '"' for char in value[1:-1]):
        return None
    return value

def _write_all(fd, data):
    view = memoryview(data)
    while view:
        try:
            written = os.write(fd, view)
        except InterruptedError:
            continue
        if written <= 0:
            raise OSError("Short write to partial")
        view = view[written:]

def _write_etag(fd, value):
    if fd is None:
        return
    os.ftruncate(fd, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    if value:
        _write_all(fd, value.encode("ascii"))
    os.fsync(fd)

def _read_etag(fd):
    raw = os.pread(fd, 514, 0)
    if len(raw) > 512:
        return None
    try:
        return _strong_etag(raw.decode("ascii"))
    except UnicodeDecodeError:
        return None

def _send_status(fd, payload):
    _write_all(fd, json.dumps(payload, separators=(",", ":")).encode("utf-8"))

def _perform_transfer(fd, artifact, opener, offset, size, deadline,
                      etag_fd=None, expected_etag=None):
    """Transfer protocol; the production caller is always an isolated worker."""
    _validate_artifact_url(artifact["url"])
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Transfer deadline")
    headers = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
        if expected_etag:
            headers["If-Range"] = expected_etag
    with opener.open(
        urllib.request.Request(artifact["url"], headers=headers),
        timeout=min(remaining, 10),
    ) as response:
        if response.headers.get("Content-Encoding", "identity") != "identity":
            raise ValueError("Unexpected encoding")
        response_etag = _strong_etag(response.headers.get("ETag"))
        restart = False
        if offset:
            if response.status == 206:
                if response.headers.get("Content-Range") != f"bytes {offset}-{size-1}/{size}":
                    raise ValueError("Invalid Content-Range")
                if expected_etag and response_etag != expected_etag:
                    raise ValueError("ETag changed during resume")
            elif response.status == 200 and expected_etag:
                # If-Range detected a different representation; restart cleanly.
                restart = True
                offset = 0
            else:
                raise ValueError("Invalid Content-Range")
        elif response.status != 200:
            raise ValueError("Unexpected response")
        start_offset = offset
        expected_remaining = size - offset
        declared_length = None
        get_all = getattr(response.headers, "get_all", None)
        if get_all is not None:
            for name in ("Content-Length", "Content-Range", "ETag", "Content-Encoding"):
                if len(get_all(name, [])) > 1:
                    raise ValueError("Duplicate artifact response header")
        content_length = response.headers.get("Content-Length")
        if content_length is not None:
            text = str(content_length).strip()
            if not text.isascii() or not text.isdigit():
                raise ValueError("Invalid Content-Length")
            declared_length = int(text)
            if declared_length < expected_remaining:
                raise ValueError("Invalid Content-Length")
        if time.monotonic() >= deadline:
            raise TimeoutError("Transfer deadline")
        if restart:
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
        _write_etag(etag_fd, response_etag)
        try:
            while offset < size:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Transfer deadline")
                block = response.read(min(1024 * 1024, size - offset))
                if time.monotonic() >= deadline:
                    raise TimeoutError("Transfer deadline")
                if not block:
                    raise ValueError("Truncated transfer")
                _write_all(fd, block)
                offset += len(block)
            extra = response.read(1)
            if time.monotonic() >= deadline:
                raise TimeoutError("Transfer deadline")
            if extra:
                raise ValueError("Oversized response")
            if declared_length is not None and declared_length != expected_remaining:
                raise ValueError("Invalid Content-Length")
        except http.client.IncompleteRead as exc:
            raise ValueError("Truncated transfer") from exc
    os.fsync(fd)
    if time.monotonic() >= deadline:
        raise TimeoutError("Transfer deadline")
    return {"ok": True, "bytes_written": size - start_offset}


def _set_parent_death_signal(parent_pid):
    """Linux parent death containment, including the pre-prctl race."""
    if os.getppid() != parent_pid:
        raise RuntimeError("Transfer parent exited")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    if os.getppid() != parent_pid:
        raise RuntimeError("Transfer parent exited")


def _transfer_error(status, returncode):
    if not isinstance(status, dict):
        raise ValueError("Invalid transfer worker status")
    if status.get("ok") is True and returncode == 0:
        return None
    kind = status.get("type")
    message = str(status.get("message", "Transfer worker failed"))
    if kind == "TimeoutError":
        return TimeoutError(message)
    if kind == "ValueError":
        return ValueError(message)
    if kind == "OSError":
        return OSError(status.get("errno"), message)
    return RuntimeError(message)

def _terminate_worker(proc):
    """Escalate and reap within a bounded cleanup interval.

    If the kernel cannot reap a killed process, fail closed. The inherited
    locked partial descriptor remains held by that worker until it exits.
    """
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=0.25)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=1.0)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Transfer worker could not be reaped within cleanup bound") from exc


def _run_subprocess_worker(fd, artifact, offset, size, deadline, etag_fd=None, expected_etag=None,
                           lease_fd=None):
    if deadline <= _TRUE_MONOTONIC():
        raise TimeoutError("Transfer deadline")
    config = json.dumps({
        "fd": fd, "url": artifact["url"], "offset": offset, "size": size,
        "deadline": deadline, "etag_fd": etag_fd, "expected_etag": expected_etag,
        "parent_pid": os.getpid(),
    }, separators=(",", ":"))
    pass_fds = tuple(dict.fromkeys(f for f in (fd, etag_fd, lease_fd) if f is not None))
    proc = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "--transfer-worker", config],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        pass_fds=pass_fds, close_fds=True,
    )
    raw = bytearray()
    try:
        os.set_blocking(proc.stdout.fileno(), False)
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            eof = False
            while not eof:
                remaining = deadline - _TRUE_MONOTONIC()
                if remaining <= 0:
                    raise TimeoutError("Transfer deadline")
                if not sel.select(min(remaining, 0.05)):
                    continue
                try:
                    chunk = os.read(proc.stdout.fileno(), min(4096, _STATUS_LIMIT + 1 - len(raw)))
                except BlockingIOError:
                    continue
                if not chunk:
                    eof = True
                else:
                    raw.extend(chunk)
                    if len(raw) > _STATUS_LIMIT:
                        raise ValueError("Transfer worker status exceeds limit")
            remaining = deadline - _TRUE_MONOTONIC()
            if remaining <= 0:
                raise TimeoutError("Transfer deadline")
            try:
                returncode = proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired as exc:
                raise TimeoutError("Transfer deadline") from exc
        if _TRUE_MONOTONIC() >= deadline:
            raise TimeoutError("Transfer deadline")
        if not raw:
            raise ValueError("Transfer worker terminated without status")
        try:
            status = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid transfer worker status") from exc
        error = _transfer_error(status, returncode)
        if error is not None:
            raise error
        return status
    except BaseException:
        _terminate_worker(proc)
        raise
    finally:
        proc.stdout.close()


def _worker_main(config_raw):
    try:
        config = json.loads(config_raw)
        _set_parent_death_signal(int(config["parent_pid"]))
        fd = int(config["fd"])
        etag_fd = config.get("etag_fd")
        etag_fd = int(etag_fd) if etag_fd is not None else None
        status = _perform_transfer(
            fd, {"url": config["url"]}, _default_opener(), int(config["offset"]),
            int(config["size"]), float(config["deadline"]), etag_fd, config.get("expected_etag"),
        )
        _send_status(1, status)
        os._exit(0)
    except BaseException as exc:
        try:
            if "fd" in locals():
                os.fsync(fd)
        except OSError:
            pass
        try:
            status = {"ok": False, "type": type(exc).__name__, "message": str(exc)[:4096]}
            if isinstance(exc, OSError) and exc.errno is not None:
                status["errno"] = exc.errno
            _send_status(1, status)
        except BaseException:
            pass
        os._exit(1)


@contextlib.contextmanager
def cache_lease(directory, *, inherited=None, message="Cache directory must be private"):
    """Serialize cooperating batches for one cache without a lock-file race."""
    dfd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(dfd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError(message)
        if inherited is not None:
            owner = os.fstat(inherited)
            if (owner.st_dev, owner.st_ino) != (info.st_dev, info.st_ino):
                raise ValueError("Cache reservation directory changed")
            yield inherited
        else:
            try:
                fcntl.flock(dfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("Cache capacity reservation is locked") from exc
            yield dfd
    finally:
        # Do not explicitly unlock: an inherited descriptor must retain the
        # lease until a killed or interrupted worker actually stops.
        os.close(dfd)


def resume(directory, artifact, opener, cache, timeout=120, metrics=False, *, _lease_fd=None):
    if not isinstance(artifact, dict):
        raise ValueError("Invalid artifact identity")
    digest, size = artifact.get("sha256"), artifact.get("size")
    if (not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)
            or type(size) is not int or size <= 0):
        raise ValueError("Invalid artifact identity")
    if (type(timeout) not in (int, float) or isinstance(timeout, bool)
            or not 0 < timeout <= 3600):
        raise ValueError("Invalid transfer limits")
    _validate_artifact_url(artifact["url"])
    if opener is not None:
        raise ValueError("Callable transfer openers are not supported")
    deadline = _TRUE_MONOTONIC() + timeout
    with cache_lease(directory, inherited=_lease_fd, message="Unsafe partial directory") as lease_fd:
        return _resume_locked(directory, artifact, cache, deadline, metrics, lease_fd)


def _resume_locked(directory, artifact, cache, deadline, metrics, lease_fd):
    digest, size = artifact["sha256"], artifact["size"]
    dfd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(dfd)
        owner = os.fstat(lease_fd)
        if ((info.st_dev, info.st_ino) != (owner.st_dev, owner.st_ino)
                or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700):
            raise ValueError("Unsafe partial directory")
        fd = os.open(".partial-"+digest, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=dfd)
        try:
            meta_fd = os.open(".partial-"+digest+".etag", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=dfd)
        except BaseException:
            os.close(fd)
            raise
        try:
            with os.fdopen(fd, "r+b") as stream:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
                    raise ValueError("Unsafe partial file")
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise ValueError("Partial file is locked") from exc
                meta_info = os.fstat(meta_fd)
                if (not stat.S_ISREG(meta_info.st_mode) or meta_info.st_uid != os.getuid()
                        or meta_info.st_nlink != 1 or stat.S_IMODE(meta_info.st_mode) != 0o600
                        or meta_info.st_size > 512):
                    raise ValueError("Unsafe partial metadata")
                stored_etag = _read_etag(meta_fd)
                if stored_etag is None and meta_info.st_size:
                    _write_etag(meta_fd, None)
                offset = stream.seek(0, os.SEEK_END)
                if offset > size:
                    raise ValueError("Oversized partial")
                space = os.fstatvfs(dfd)
                # The persistent partial and the later verified cache copy coexist.
                allocated = min(offset, os.fstat(fd).st_blocks * 512)
                if space.f_bavail * space.f_frsize < (size - allocated) + size:
                    raise ValueError("Insufficient disk space")
                # Size alone cannot prove the previous worker validated EOF.
                # A killed worker can leave every expected byte yet never see
                # EOF (or see a late extra byte). Reacquire rather than publish
                # such a complete but unqualified partial.
                if offset == size:
                    stream.seek(0)
                    stream.truncate(0)
                    os.fsync(fd)
                    _write_etag(meta_fd, None)
                    stored_etag = None
                    offset = 0
                os.fsync(dfd)
                bytes_written = 0
                attempts = 0
                while True:
                    attempts += 1
                    if offset < size:
                        if _TRUE_MONOTONIC() >= deadline:
                            raise TimeoutError("Transfer deadline")
                        transfer_error = None
                        try:
                            status = _run_subprocess_worker(
                                fd, artifact, offset, size, deadline, meta_fd, stored_etag, lease_fd)
                        except BaseException as exc:
                            transfer_error = exc
                        finally:
                            stream.flush()
                        if isinstance(transfer_error, RuntimeError) and str(transfer_error).startswith("Transfer worker could not be reaped"):
                            raise transfer_error
                        os.fsync(fd)
                        if transfer_error is not None:
                            raise transfer_error
                        if _TRUE_MONOTONIC() >= deadline:
                            raise TimeoutError("Transfer deadline")
                        received = status.get("bytes_written")
                        if type(received) is not int or not 0 <= received <= size:
                            raise ValueError("Invalid transfer worker byte count")
                        bytes_written += received
                        offset = size
                    stream.seek(0)
                    try:
                        cache.verify(stream, digest, size)
                    except ValueError:
                        if attempts >= 2:
                            raise
                        stream.seek(0)
                        stream.truncate(0)
                        os.fsync(fd)
                        _write_etag(meta_fd, None)
                        stored_etag = None
                        offset = 0
                        continue
                    stream.seek(0)
                    result = cache.acquire(directory, stream, digest, size, _directory_fd=lease_fd)
                    try:
                        for name, held in ((".partial-"+digest, fd), (".partial-"+digest+".etag", meta_fd)):
                            named = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                            opened = os.fstat(held)
                            if (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):
                                raise ValueError("Partial resource changed before cleanup")
                        os.unlink(".partial-"+digest, dir_fd=dfd)
                        os.unlink(".partial-"+digest+".etag", dir_fd=dfd)
                        os.fsync(dfd)
                    except BaseException:
                        os.close(result[0])
                        raise
                    return (*result, bytes_written) if metrics else result
        finally:
            os.close(meta_fd)
    finally:
        os.close(dfd)

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--transfer-worker":
        _worker_main(sys.argv[2])
    raise SystemExit(2)
