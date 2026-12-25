"""Resolve and qualify the Node executable used in generated service units."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import sys


CANONICAL_NODE_PATHS = (
    Path("/opt/cptr-toolchain/bin/node"),
    Path("/usr/bin/node"),
)


def _check_directory_chain(path: Path, root_uid: int, trusted: bool) -> None:
    current = path
    while True:
        info = current.lstat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise ValueError(f"Node runtime path has an unsafe directory: {current}")
        if trusted and (info.st_uid != root_uid or info.st_mode & 0o022):
            raise ValueError(f"Node runtime directory is not root-controlled: {current}")
        if current == current.parent:
            break
        current = current.parent


def _qualify(path: Path, *, root_uid: int, trusted: bool) -> Path:
    if not path.is_absolute() or any(character.isspace() for character in str(path)):
        raise ValueError("Node runtime path must be absolute and contain no whitespace")
    try:
        leaf = path.lstat()
        resolved = path.resolve(strict=True)
        info = resolved.stat()
    except OSError as error:
        raise ValueError("Node runtime does not resolve to an executable") from error
    if not (stat.S_ISREG(info.st_mode) and os.access(resolved, os.X_OK)):
        raise ValueError("Node runtime is not a regular executable")
    if trusted:
        if leaf.st_uid != root_uid or info.st_uid != root_uid or info.st_mode & 0o022:
            raise ValueError("Privileged Node runtime is not root-owned and protected")
        _check_directory_chain(path.parent, root_uid, True)
        _check_directory_chain(resolved.parent, root_uid, True)
    result = subprocess.run(
        [str(resolved), "-p", "process.versions.node.split('.')[0]"],
        capture_output=True, text=True, timeout=10,
    )
    if result.returncode or result.stdout.strip() != "22":
        raise ValueError("Node 22 is required for CPTR service runtime")
    return path


def resolve_node_runtime(
    environ: dict[str, str] | None = None,
    *,
    effective_uid: int | None = None,
    root_uid: int = 0,
    canonical_paths: tuple[Path, ...] = CANONICAL_NODE_PATHS,
) -> Path:
    env = os.environ if environ is None else environ
    euid = os.geteuid() if effective_uid is None else effective_uid
    override = env.get("CPTR_NODE_RUNTIME", "")
    if override:
        if euid == root_uid:
            raise ValueError("Privileged Node runtime overrides are not allowed")
        if env.get("CPTR_ONECLICK_CI") != "true" or env.get("GITHUB_ACTIONS") != "true":
            raise ValueError("Node runtime override is restricted to unprivileged CI fixtures")
        return _qualify(Path(override), root_uid=root_uid, trusted=False)
    for candidate in canonical_paths:
        if os.path.lexists(candidate):
            return _qualify(candidate, root_uid=root_uid, trusted=True)
    raise ValueError("No qualified Node 22 runtime at the approved system paths")


def main() -> None:
    try:
        print(resolve_node_runtime())
    except (OSError, ValueError) as error:
        print(f"Node runtime qualification failed: {error}", file=sys.stderr)
        raise SystemExit(69) from None


if __name__ == "__main__":
    main()
