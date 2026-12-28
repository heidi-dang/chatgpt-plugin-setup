"""Opt-in new-build stage compaction; retain build-only directories intact.

Run only after build and test gates, before build-complete publication.
The sibling archive is developer-owned evidence, not an authenticated runtime
artifact. A failed/interrupted move leaves everything and its intent intact;
the existing supervised build must not publish a partial stage.
"""
import ctypes
import json
import os
from pathlib import Path
import stat
import sys
import uuid

ONLY_BUILD = ("computer/cptr/frontend/node_modules", "extension/node_modules")
REQUIRED = ("computer/cptr/frontend/build/index.html", "extension/dist/manifest.json",
            "plugin/dist/server/index.js", "plugin/node_modules", "computer/.venv/bin/cptr")


def identity(info):
    return [info.st_dev, info.st_ino]


def directory(path, uid):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o022:
        raise ValueError(f"Untrusted build directory: {path}")
    return info


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def record(path, value):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(value, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    sync_dir(path.parent)


def archive_parents(archive, destination, uid):
    parent = archive
    for part in destination.relative_to(archive).parts[:-1]:
        child = parent / part
        try:
            child.mkdir(mode=0o700)
        except FileExistsError:
            pass
        directory(child, uid)
        # Persist each ancestor link before moving the only copy into it.
        sync_dir(parent)
        parent = child


def move_noreplace(source, destination):
    src = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    dst = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                           ctypes.c_char_p, ctypes.c_uint]
        if rename(src, os.fsencode(source.name), dst, os.fsencode(destination.name), 1) != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))
        os.fsync(src)
        os.fsync(dst)
    finally:
        os.close(src)
        os.close(dst)


def verify_no_retained_links(stage, excluded):
    for directory_name, dirs, files in os.walk(stage, followlinks=False):
        parent = Path(directory_name)
        for name in list(dirs):
            if parent / name in excluded:
                dirs.remove(name)
        for name in dirs + files:
            p = parent / name
            if p.is_symlink():
                target = p.resolve(strict=True)
                if any(target.is_relative_to(path) for path in excluded):
                    raise ValueError("Retained runtime symlink depends on archived build-only path")


def compact(stage, *, fault=lambda _: None):
    uid = os.geteuid()
    if uid == 0:
        raise ValueError("Compact only a newly built unprivileged stage")
    stage = Path(os.path.abspath(stage))
    if any(p.is_symlink() for p in (stage, *stage.parents)):
        raise ValueError("Symlink in build-stage path")
    info = directory(stage, uid)
    if stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError("Stage must be private before compaction")
    parent = directory(stage.parent, uid)
    if any(os.path.lexists(stage / m) for m in ("build-complete", "build-complete.pending", "compact-runtime.json")):
        raise ValueError("Refusing to compact a completed or previously processed stage")
    for name in REQUIRED:
        if not (stage / name).exists():
            raise ValueError(f"Required runtime artifact missing: {name}")
    paths = [stage / name for name in ONLY_BUILD]
    identities = {}
    for path in paths:
        for ancestor in (path, *path.parents):
            if ancestor == stage:
                break
            directory(ancestor, uid)
        identities[str(path.relative_to(stage))] = identity(path.lstat())
    verify_no_retained_links(stage, paths)
    archive = stage.parent / f".{stage.name}.build-evidence-{uuid.uuid4().hex}"
    archive.mkdir(mode=0o700)
    sync_dir(stage.parent)
    if identity(stage.parent.lstat()) != identity(parent):
        raise ValueError("Build parent changed while creating archive")
    intent = {"version": 1, "phase": "intent", "archive": archive.name,
              "stage": stage.name, "stage_identity": identity(info),
              "paths": identities, "archive_scope": "developer-owned-build-evidence-not-runtime"}
    record(archive / "intent.json", intent)
    for index, path in enumerate(paths):
        name = str(path.relative_to(stage))
        if identity(directory(stage, uid)) != identity(info) or identity(directory(path, uid)) != identities[name]:
            raise ValueError("Build stage or archive input changed")
        destination = archive / name
        archive_parents(archive, destination, uid)
        move_noreplace(path, destination)
        if identity(destination.lstat()) != identities[name]:
            raise ValueError("Archived directory identity changed")
        # A separate append-only receipt per move preserves recovery evidence.
        record(archive / f"moved-{index}.json", {"path": name, "identity": identities[name]})
        fault(f"moved:{index}")
    complete = dict(intent, phase="archived")
    record(archive / "complete.json", complete)
    record(stage / "compact-runtime.json", complete)
    return archive


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            sys.exit(64)
        print(f"Build-only dependency trees retained in {compact(Path(sys.argv[1]))}")
    except (OSError, ValueError) as exc:
        print(f"Compact runtime failed closed: {exc}", file=sys.stderr)
        sys.exit(65)
