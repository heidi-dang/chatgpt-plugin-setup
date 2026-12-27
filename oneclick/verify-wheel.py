#!/usr/bin/env python3
"""Verify the complete frontend payload of a single wheel."""
import sys
from pathlib import Path
from zipfile import ZipFile


def verify(source, directory):
    wheels = list(directory.glob("*.whl"))
    if len(wheels) != 1:
        raise ValueError("expected exactly one wheel")
    prefix = "cptr/frontend/build/"
    root = source / prefix
    files = {prefix + p.relative_to(root).as_posix(): p
             for p in root.rglob("*") if p.is_file()}
    if prefix + "index.html" not in files:
        raise ValueError("missing frontend index")
    with ZipFile(wheels[0]) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or archive.testzip() is not None:
            raise ValueError("invalid wheel archive")
        actual = {n for n in names if n.startswith(prefix) and not n.endswith("/")}
        if actual != files.keys():
            raise ValueError("frontend file inventory mismatch")
        for name, path in files.items():
            if archive.read(name) != path.read_bytes():
                raise ValueError(f"frontend asset mismatch: {name}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
