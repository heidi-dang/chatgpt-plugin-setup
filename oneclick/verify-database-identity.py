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
import tempfile
import shutil

SCOPES = {"workspace:read", "task:read", "coding:read", "git:read"}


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
            with wal.open("rb") as stream:
                header = stream.read(32)
            if header and (len(header) != 32 or header[:4] not in (b"\x37\x7f\x06\x82", b"\x37\x7f\x06\x83")):
                raise ValueError("Invalid WAL header")
            shutil.copyfile(wal, Path(str(copy) + "-wal"))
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

