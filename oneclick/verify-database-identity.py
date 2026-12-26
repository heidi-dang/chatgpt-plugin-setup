"""Offline identity verification for the pinned development SQLite backend."""
import contextlib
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
    with os.fdopen(os.open(token, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Unsafe credential")
        match = re.fullmatch(rb"CPTR_API_TOKEN=([A-Za-z0-9_-]{64})\n", stream.read(256))
        if not match:
            raise ValueError("Invalid credential")
        digest = hashlib.sha256(match.group(1)).hexdigest()
    info = db.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
        raise ValueError("Unsafe database")
    # Work on a private copy, including WAL, never create sidecars in source.
    # Caller must ensure offline operation; reject changes during copying.
    paths = [db, token, *(Path(str(db) + s) for s in ("-wal", "-shm", "-journal"))]
    def fingerprint():
        result = {}
        for path in paths:
            if os.path.lexists(path):
                st = path.lstat()
                if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
                    raise ValueError("Unsafe database input")
                result[path.name] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        return result
    before = fingerprint()
    if db.name + "-journal" in before:
        raise ValueError("Database requires offline recovery")
    with tempfile.TemporaryDirectory(prefix="cptr-identity-") as tmp:
        copy = Path(tmp) / db.name
        shutil.copyfile(db, copy)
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
            if role != "user" or not isinstance(key, str) or not hmac.compare_digest(key, digest) or set(json.loads(scopes)) != SCOPES:
                raise ValueError("Bootstrap identity mismatch")


if __name__ == "__main__":
    if os.geteuid() == 0:
        raise SystemExit("Service account required")
    verify(Path("/var/lib/cptr/data"))
