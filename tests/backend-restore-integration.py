"""Round-trip a genuine pinned backend database in a disposable CI fixture."""
import asyncio
from contextlib import closing
import os
from pathlib import Path
import runpy
import sqlite3
import tempfile

from cptr.env import DB_FILE
from cptr.utils.db import init_db

base = Path(__file__).resolve().parent
backup = runpy.run_path(str(base / "sqlite-backup.py"))["backup"]
restore = runpy.run_path(str(base / "sqlite-restore.py"))["restore"]
assert os.environ.get("GITHUB_ACTIONS") == "true"
assert os.geteuid() != 0
assert DB_FILE.parent.resolve() == (base / "source").resolve()
asyncio.run(init_db())
with tempfile.TemporaryDirectory(dir=base) as tmp:
    root = Path(tmp)
    snapshot = root / "snapshot.db"
    target = root / "restore"
    target.mkdir(mode=0o700)
    with closing(sqlite3.connect(DB_FILE)) as db:
        db.execute("INSERT INTO config(key,value) VALUES (?,?)", ("ci.restore.fixture", "42"))
        db.commit()
        expected = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall()
        expected_value = db.execute("SELECT value,typeof(value) FROM config WHERE key=?", ("ci.restore.fixture",)).fetchone()
        assert expected_value == (42, "integer"), "unexpected source fixture storage"
        backup(DB_FILE, snapshot)
    restore(snapshot, target / "app.db")
    with closing(sqlite3.connect(target / "app.db")) as db:
        assert db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall() == expected
        assert db.execute("SELECT value,typeof(value) FROM config WHERE key=?", ("ci.restore.fixture",)).fetchone() == expected_value
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert (target / "app.db").stat().st_mode & 0o777 == 0o600
print("Genuine pinned backend SQLite backup/restore round trip passed")
