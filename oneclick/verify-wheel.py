#!/usr/bin/env python3
"""Verify wheel member integrity, complete RECORD coverage and packaged sources."""
import base64
import csv
import hashlib
import io
import stat
import sys
from pathlib import Path
from zipfile import ZipFile

MAX_ENTRIES = 100000
MAX_BYTES = 8 * 1024**3
MAX_RECORD = 16 * 1024**2


def safe_name(name):
    logical = name[:-1] if name.endswith("/") else name
    if (not logical or name.startswith("/") or "\\" in name
            or any(part in ("", ".", "..") for part in logical.split("/"))):
        raise ValueError("unsafe wheel member")
    return logical


def digest_stream(stream, algorithm="sha256"):
    digest = hashlib.new(algorithm)
    count = 0
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        count += len(block)
        if count > MAX_BYTES:
            raise ValueError("wheel member exceeds limit")
        digest.update(block)
    return digest.digest(), count


def source_digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"unsafe wheel source: {path.name}")
    with path.open("rb") as stream:
        return digest_stream(stream)[0]


def verify(source, directory):
    wheels = list(directory.glob("*.whl"))
    if len(wheels) != 1 or wheels[0].is_symlink() or not wheels[0].is_file():
        raise ValueError("expected exactly one regular wheel")
    prefix = "cptr/frontend/build/"
    root = source / prefix
    if root.is_symlink() or not root.is_dir():
        raise ValueError("missing or unsafe frontend build")
    files = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("unsafe frontend source link")
        if path.is_file():
            files[prefix + path.relative_to(root).as_posix()] = path
    if prefix + "index.html" not in files:
        raise ValueError("missing frontend index")
    with ZipFile(wheels[0]) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ENTRIES or sum(x.file_size for x in entries) > MAX_BYTES:
            raise ValueError("wheel archive limit exceeded")
        normalized = set()
        regular = {}
        for item in entries:
            name = safe_name(item.filename)
            if name in normalized:
                raise ValueError("duplicate wheel member")
            normalized.add(name)
            kind = stat.S_IFMT(item.external_attr >> 16)
            if item.is_dir():
                if kind not in (0, stat.S_IFDIR):
                    raise ValueError("unsafe wheel directory")
                continue
            if kind not in (0, stat.S_IFREG) or item.flag_bits & 1:
                raise ValueError("unsafe wheel member type")
            regular[name] = item
        records = [name for name in regular if name.endswith(".dist-info/RECORD") and name.count("/") == 1]
        if len(records) != 1:
            raise ValueError("expected exactly one wheel RECORD")
        record = records[0]
        dist_info = record.rsplit("/", 1)[0] + "/"
        if not {dist_info + "WHEEL", dist_info + "METADATA"} <= regular.keys():
            raise ValueError("wheel metadata incomplete")
        if regular[record].file_size > MAX_RECORD:
            raise ValueError("wheel RECORD exceeds limit")
        try:
            rows = list(csv.reader(io.StringIO(archive.read(record).decode("utf-8"), newline="")))
        except (UnicodeDecodeError, csv.Error) as exc:
            raise ValueError("invalid wheel RECORD") from exc
        seen = set()
        hashes = {}
        for row in rows:
            if len(row) != 3:
                raise ValueError("invalid wheel RECORD row")
            name, checksum, size = row
            if safe_name(name) != name or name not in regular or name in seen:
                raise ValueError("invalid or duplicate wheel RECORD path")
            seen.add(name)
            if name == record:
                if checksum or size:
                    raise ValueError("invalid wheel RECORD self-entry")
                continue
            algo, sep, expected = checksum.partition("=")
            if not sep or algo not in ("sha256", "sha384", "sha512") or not expected or not size.isascii() or not size.isdigit():
                raise ValueError("missing or invalid wheel RECORD integrity")
            with archive.open(regular[name]) as stream:
                actual, count = digest_stream(stream, algo)
            encoded = base64.urlsafe_b64encode(actual).rstrip(b"=").decode("ascii")
            if expected != encoded or int(size) != count or count != regular[name].file_size:
                raise ValueError(f"wheel RECORD integrity mismatch: {name}")
            if algo == "sha256":
                hashes[name] = actual
        if seen != regular.keys():
            raise ValueError("wheel RECORD inventory mismatch")
        actual_frontend = {name for name in regular if name.startswith(prefix)}
        if actual_frontend != files.keys():
            raise ValueError("frontend file inventory mismatch")
        packaged = source / "cptr"
        expected_python = {p.relative_to(source).as_posix() for p in packaged.rglob("*.py")
                           if not p.relative_to(source).as_posix().startswith("cptr/frontend/")}
        actual_python = {name for name in regular if name.startswith("cptr/") and name.endswith(".py")
                         and not name.startswith(prefix)}
        if actual_python != expected_python:
            raise ValueError("backend Python inventory mismatch")
        for name in regular:
            if name.startswith(dist_info):
                continue
            if not name.startswith("cptr/"):
                raise ValueError("unexpected wheel top-level resource")
            path = files.get(name, source / name)
            if name == "cptr/CHANGELOG.md":
                path = source / "CHANGELOG.md"
            expected = source_digest(path)
            actual = hashes.get(name)
            if actual is None:
                with archive.open(regular[name]) as stream:
                    actual = digest_stream(stream)[0]
            if actual != expected:
                raise ValueError(f"packaged source mismatch: {name}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
