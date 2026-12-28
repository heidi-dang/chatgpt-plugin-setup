#!/usr/bin/env python3
"""Restore a CPTR snapshot to a new file in a private, isolated directory."""
import argparse
import os
from pathlib import Path
import runpy
import sqlite3

backup = runpy.run_path(str(Path(__file__).with_name("sqlite-backup.py")))["backup"]
REVISION = "0046"
REQUIRED = {
    "config": {"key", "value", "updated_at"},
    "users": {"id"},
    "workbench_sessions": {"id"},
    "admin_session_grants": {"id", "workbench_session_id", "user_id", "granted_at", "expires_at", "revoked_at"},
    "admin_session_grant_events": {"id", "workbench_session_id", "user_id", "action", "details", "created_at"},
}


def validate(db):
    db.execute("PRAGMA trusted_schema=OFF")
    if db.execute("SELECT version_num FROM alembic_version").fetchall() != [(REVISION,)]:
        raise ValueError("incompatible migration revision")
    for table, columns in REQUIRED.items():
        if db.execute("SELECT type FROM sqlite_master WHERE name=?", (table,)).fetchall() != [("table",)]:
            raise ValueError("missing required table")
        if not columns <= {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}:
            raise ValueError("missing required columns")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("foreign key violation")


def restore(source, destination):
    source, destination = Path(source), Path(destination)
    # Require a newly selected empty directory; never restore beside live data.
    parent = destination.parent
    if parent.is_symlink() or any(parent.iterdir()):
        raise ValueError("restore directory must be empty and not a symlink")
    if parent.resolve().is_relative_to(Path("/var/lib/cptr")):
        raise ValueError("live CPTR directory prohibited")
    backup(source, destination, validate=validate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot")
    parser.add_argument("destination")
    args = parser.parse_args()
    try:
        restore(args.snapshot, args.destination)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Restore failed ({type(exc).__name__}); inspect isolated destination before retry.\n")
    print("Isolated restore published; no service activation performed.")


if __name__ == "__main__":
    main()
