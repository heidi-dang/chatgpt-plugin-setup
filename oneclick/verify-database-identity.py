"""Offline identity verification for the pinned development SQLite backend."""
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import struct
import tempfile
import shutil

SCOPES = {"workspace:read", "task:read", "coding:read", "git:read"}


def wal_checksum(data, order, seed=(0, 0)):
    first, second = seed
    for a, b in struct.iter_unpack(order + "II", data):
        first = (first + a + second) & 0xffffffff
        second = (second + b + first) & 0xffffffff
    return first, second


def validate_wal(path):
    """Fail closed on corruption SQLite could otherwise treat as an empty tail.

    Frames from a previous checkpoint generation may remain after a WAL reset;
    their salts differ and SQLite ignores them. Reject malformed current-
    generation frames and incomplete tails rather than claim uncertain identity.
    """
    with path.open("rb") as stream:
        header = stream.read(32)
        if not header:  # SQLite may leave an empty WAL after checkpoint.
            return
        if len(header) != 32:
            raise ValueError("Invalid WAL header")
        magic, version, page_size = struct.unpack(">III", header[:12])
        if (magic not in (0x377f0682, 0x377f0683) or version != 3007000
                or not 512 <= page_size <= 65536 or page_size & (page_size - 1)):
            raise ValueError("Invalid WAL header")
        order = "<" if magic == 0x377f0682 else ">"
        checksum = wal_checksum(header[:24], order)
        if checksum != struct.unpack(">II", header[24:]):
            raise ValueError("Invalid WAL header checksum")
        salt = header[16:24]
        stale = False
        current = False
        while True:
            frame = stream.read(24)
            if not frame:
                break
            page = stream.read(page_size)
            if len(frame) != 24 or len(page) != page_size:
                raise ValueError("Incomplete WAL frame")
            if frame[8:16] != salt:
                # A stale tail from a reset has an older checkpoint salt.
                # Same generation with a different second salt is corruption;
                # an all-stale nonempty WAL is also ambiguous, refuse it.
                if not current or frame[8:12] == salt[:4]:
                    raise ValueError("Invalid WAL frame salt")
                stale = True
                continue
            if stale or struct.unpack(">I", frame[:4])[0] == 0:
                raise ValueError("Invalid WAL frame generation")
            current = True
            checksum = wal_checksum(frame[:8], order, checksum)
            checksum = wal_checksum(page, order, checksum)
            if checksum != struct.unpack(">II", frame[16:24]):
                raise ValueError("Invalid WAL frame checksum")


def verify(root):
    root = Path(root)
    token = root / "oneclick-bootstrap.env"
    db = root / "app.db"
    # The pinned backend uses SQLite's Unix VFS. Lock the pending, reserved
    # and shared byte ranges exclusively without modifying source bytes.
    # Keep one descriptor open: POSIX locks are released by *any* close of
    # a descriptor for the same inode in this process.
    with os.fdopen(os.open(db, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
            raise ValueError("Unsafe database")
        try:
            fcntl.lockf(source.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB, 512, 0x40000000)
        except BlockingIOError as error:
            raise ValueError("Database is not quiescent") from error
        return verify_locked(root, db, token, source)


def verify_locked(root, db, token, source):
    # Work on a private copy, including WAL, never create sidecars in source.
    # Caller must ensure offline operation; reject changes during copying.
    paths = [db, token, *(Path(str(db) + s) for s in ("-wal", "-shm", "-journal"))]
    def fingerprint():
        result = {}
        for path in paths:
            if os.path.lexists(path):
                st = path.lstat()
                if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1:
                    raise ValueError("Unsafe database input")
                result[path.name] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        return result
    before = fingerprint()
    source_info = os.fstat(source.fileno())
    if before.get(db.name, ())[:2] != (source_info.st_dev, source_info.st_ino):
        raise ValueError("Database changed before verification")
    with os.fdopen(os.open(token, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Unsafe credential")
        match = re.fullmatch(rb"CPTR_API_TOKEN=([A-Za-z0-9_-]{64})\n", stream.read(256))
        if not match:
            raise ValueError("Invalid credential")
        digest = hashlib.sha256(match.group(1)).hexdigest()
    if db.name + "-journal" in before:
        raise ValueError("Database requires offline recovery")
    with tempfile.TemporaryDirectory(prefix="cptr-identity-") as tmp:
        copy = Path(tmp) / db.name
        with copy.open("wb") as dest:
            shutil.copyfileobj(source, dest)
        wal = Path(str(db) + "-wal")
        if wal.name in before:
            copied_wal = Path(str(copy) + "-wal")
            with os.fdopen(os.open(wal, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                info = os.fstat(stream.fileno())
                if before[wal.name][:2] != (info.st_dev, info.st_ino) or not stat.S_ISREG(info.st_mode):
                    raise ValueError("WAL changed before verification")
                with copied_wal.open("wb") as dest:
                    shutil.copyfileobj(stream, dest)
            validate_wal(copied_wal)
        if fingerprint() != before:
            raise ValueError("Database changed during verification")
        with contextlib.closing(sqlite3.connect(copy.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Database integrity check failed")
            if conn.execute("SELECT version_num FROM alembic_version").fetchall() != [("0046",)]:
                raise ValueError("Unexpected schema revision")
            rows = conn.execute("""SELECT u.role, k.key_hash, k.scopes FROM auths a
                JOIN users u ON u.id=a.user_id JOIN control_api_keys k ON k.user_id=u.id
                WHERE a.username=? AND k.name=?""", ("cptr-oneclick", "oneclick-readonly")).fetchall()
            if len(rows) != 1:
                raise ValueError("Missing or ambiguous bootstrap identity")
            role, key, scopes = rows[0]
            if role != "user" or not isinstance(key, str) or not hmac.compare_digest(key, digest) or not isinstance(decoded := json.loads(scopes), list) or len(decoded) != len(SCOPES) or set(decoded) != SCOPES:
                raise ValueError("Bootstrap identity mismatch")
        if fingerprint() != before:
            raise ValueError("Database changed during verification")


if __name__ == "__main__":
    if os.geteuid() == 0:
        raise SystemExit("Service account required")
    verify(Path("/var/lib/cptr/data"))

