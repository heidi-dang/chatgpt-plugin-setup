"""Privileged development-only adapters for the installer coordinator."""
import argparse
import hashlib
import json
import re
import sys
import os
from pathlib import Path
import runpy
import stat
import subprocess

BASE = Path(__file__).resolve().parent
core = runpy.run_path(str(BASE / "installer-coordinator.py"))


def inherited_fds():
    value = os.environ.get("CPTR_INSTALLER_LOCK_FD")
    return () if value is None else (int(value),)


def command(*args):
    subprocess.run(args, check=True, pass_fds=inherited_fds())


def script(name, *args):
    command("/bin/bash", str(BASE / name), *args)


def python(name, *args):
    command("/usr/bin/python3", "-I", str(BASE / name), *args)


class Toolchain:
    def verify(self, m):
        python("toolchain-provenance.py", "verify", "/opt/cptr-toolchain", m["node_digest"], m["uv_digest"])
        version = subprocess.check_output(["/opt/cptr-toolchain/bin/node", "-p", "process.versions.node"], text=True).strip()
        if version != m["node"]:
            raise ValueError("Node version mismatch")

    def apply(self, m):
        if not os.path.lexists("/opt/cptr-toolchain"):
            script("provision-dependencies.sh", "--fresh-development-host")
            script("acquire-toolchain.sh", m["node"], m["node_digest"], m["uv_digest"])
        python("toolchain-provenance.py", "recover", "/opt/cptr-toolchain", m["node_digest"], m["uv_digest"])
        self.verify(m)


class Host:
    def verify(self, m):
        python("host-provision-transaction.py", "--verify")
        python("language-tools-runtime.py", "verify-all")

    def apply(self, m):
        result = subprocess.run(["/usr/bin/python3", "-I", str(BASE / "host-provision-transaction.py"), "--has-journal"], pass_fds=inherited_fds())
        if result.returncode not in (0, 1):
            raise subprocess.CalledProcessError(result.returncode, result.args)
        script("provision-host.sh", "--resume-host-provisioning" if result.returncode == 0 else "--fresh-development-host")
        python("language-tools-runtime.py", "ensure-all")


class Database:
    def apply(self, m):
        script("initialize-host.sh", m["release"])

    def verify(self, m):
        script("initialize-host.sh", m["release"], "--verify")


class Bundle:
    def apply(self, m):
        script("install-development-local.sh", m["release"], "--bundle-only")

    def verify(self, m):
        script("install-development-local.sh", m["release"], "--verify-bundle")


class Units:
    def apply(self, m):
        script("install-local-units.sh", m["release"] + "/bundle")

    def verify(self, m):
        python("local-unit-transaction.py", "--verify", m["release"] + "/bundle")


def trusted(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("Untrusted directory")



def release_tuple(release):
    for path in (Path("/opt"), Path("/opt/cptr"), Path("/opt/cptr/releases"), release):
        trusted(path)
    evidence = Path("/var/lib/cptr-oneclick") / ("sealed-prebuilt-" + release.name)
    if os.path.lexists(evidence):
        module = runpy.run_path(str(BASE / "development-orchestrator.py"))
        orch = module["DevelopmentOrchestrator"](BASE, "/", 0, 0, privileged=True)
        orch.check_trusted_source()
        orch.require_state_dir()
        pins = orch.read_manifest(BASE / "releases.env", require_root_owned=True)
        orch.validate_sealed_release(release, pins)
        return orch._tuple_from_pins(pins)
    marker = release / "build-complete"
    info = marker.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_nlink != 1:
        raise ValueError("Untrusted release marker")
    pins = dict(line.split("=", 1) for line in (BASE / "releases.env").read_text().splitlines() if line and not line.startswith("#"))
    expected = [pins[key] for key in ("BACKEND_SHA", "PLUGIN_SHA", "EXTENSION_SHA")]
    if any(not re.fullmatch(r"[0-9a-f]{40}", sha) for sha in expected) or marker.read_text().split() != expected:
        raise ValueError("Release tuple mismatch")
    return " ".join(expected)


def contained_link(path, release):
    raw = os.readlink(path)
    target = Path(raw)
    if target.is_absolute():
        try:
            parts = target.relative_to(release).parts
        except ValueError as error:
            raise ValueError("External release symlink") from error
        stack = []
    else:
        parts = target.parts
        stack = list(path.parent.relative_to(release).parts)
    for part in parts:
        if part == "..":
            if not stack:
                raise ValueError("External release symlink")
            stack.pop()
        else:
            stack.append(part)
        if stack and stack[0] in ("bundle", ".prepare.lock"):
            raise ValueError("Release symlink targets excluded bundle")
    try:
        resolved = path.resolve(strict=True).relative_to(release)
    except ValueError as error:
        raise ValueError("External release symlink") from error
    if not resolved.parts or resolved.parts[0] in ("bundle", ".prepare.lock"):
        raise ValueError("Release symlink targets excluded resource")
    return raw


def walk_error(error):
    raise error


def regular_identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid,
            info.st_gid, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def hash_regular(path, expected):
    # Open exactly the regular inode inspected by the caller. Never follow a
    # replacement link or block on a substituted FIFO. Preserve the canonical
    # digest format and verify content on every call, without a stat-only cache.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or regular_identity(before) != regular_identity(expected):
            raise ValueError("Release resource changed before hashing")
        if hasattr(hashlib, "file_digest"):
            h = hashlib.file_digest(stream, "sha256")
        else:
            # Ubuntu 22.04 system Python 3.10 has no file_digest.
            h = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1048576), b""):
                h.update(chunk)
        after = os.fstat(stream.fileno())
        if regular_identity(after) != regular_identity(before):
            raise ValueError("Release resource changed during hashing")
        if regular_identity(path.lstat()) != regular_identity(before):
            raise ValueError("Release resource replaced during hashing")
        return h.hexdigest()


def artifact_digest(release, uid=0):
    """Bind staged content, excluding the separately verified generated bundle."""
    release = Path(release).absolute()
    digest = hashlib.sha256()
    links = {}
    for directory, dirs, files in os.walk(release, followlinks=False, onerror=walk_error):
        parent = Path(directory)
        if parent == release and "bundle" in dirs:
            bundle = parent / "bundle"
            if not stat.S_ISDIR(bundle.lstat().st_mode):
                raise ValueError("Untrusted excluded bundle")
            dirs.remove("bundle")
        if parent == release and ".prepare.lock" in files:
            lock = (parent / ".prepare.lock").lstat()
            if not stat.S_ISREG(lock.st_mode) or lock.st_uid != uid or stat.S_IMODE(lock.st_mode) != 0o600 or lock.st_nlink != 1 or lock.st_size:
                raise ValueError("Untrusted prepare lock")
            files.remove(".prepare.lock")
        for name in sorted(dirs + files):
            path = parent / name
            info = path.lstat()
            if info.st_uid != uid:
                raise ValueError("Foreign release resource")
            if stat.S_ISLNK(info.st_mode):
                value = ["link", contained_link(path, release)]
            elif info.st_mode & 0o022:
                raise ValueError("Writable release resource")
            elif stat.S_ISDIR(info.st_mode):
                value = ["dir", stat.S_IMODE(info.st_mode)]
            elif stat.S_ISREG(info.st_mode):
                identity = (info.st_dev, info.st_ino)
                count, total = links.get(identity, (0, info.st_nlink))
                links[identity] = (count + 1, total)
                value = ["file", stat.S_IMODE(info.st_mode), hash_regular(path, info)]
            else:
                raise ValueError("Unsupported release resource")
            digest.update(json.dumps([str(path.relative_to(release)), value], separators=(",", ":")).encode() + b"\\n")
        dirs.sort()
    if any(count != total for count, total in links.values()):
        raise ValueError("Release file has external hardlink")
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description="Development-only installer for a provisioned host and staged release")
    parser.add_argument("mode", choices=("fresh", "resume", "status", "verify"))
    parser.add_argument("release")
    parser.add_argument("node")
    parser.add_argument("node_digest")
    parser.add_argument("uv_digest")
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit(77)
    trusted(BASE)
    for path in BASE.iterdir():
        info = path.lstat()
        if info.st_uid != 0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
            raise ValueError("Untrusted installer source")
    lock = runpy.run_path(str(BASE / "global-installer-lock.py"))
    with lock["locked"]() as fd:
        os.environ[lock["KEY"]] = str(fd)
        release = Path(args.release)
        if not re.fullmatch(r"/opt/cptr/releases/[A-Za-z0-9_-]+", str(release)):
            raise ValueError("Invalid release path")
        pins = release_tuple(release)
        state = Path("/var/lib/cptr-oneclick")
        trusted(state)
        manifest = dict(release=str(release), node=args.node, node_digest=args.node_digest, uv_digest=args.uv_digest, release_tuple=pins, artifact_digest=artifact_digest(release))
        adapters = dict(toolchain=Toolchain(), host=Host(), database=Database(), bundle=Bundle(), units=Units())
        print(core["Installer"](state, manifest, adapters).run(args.mode))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit("Development installer failed: " + str(error))

