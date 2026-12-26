"""Privileged development-only adapters for the installer coordinator."""
import argparse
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
        python("toolchain-provenance.py", "recover", "/opt/cptr-toolchain", m["node_digest"], m["uv_digest"])
        version = subprocess.check_output(["/opt/cptr-toolchain/bin/node", "-p", "process.versions.node"], text=True).strip()
        if version != m["node"]:
            raise ValueError("Node version mismatch")

    def apply(self, m):
        if not os.path.lexists("/opt/cptr-toolchain"):
            script("provision-dependencies.sh", "--fresh-development-host")
            script("acquire-toolchain.sh", m["node"], m["node_digest"], m["uv_digest"])
        self.verify(m)


class Host:
    def verify(self, m):
        python("host-provision-transaction.py", "--verify")

    def apply(self, m):
        result = subprocess.run(["/usr/bin/python3", "-I", str(BASE / "host-provision-transaction.py"), "--has-journal"], pass_fds=inherited_fds())
        if result.returncode not in (0, 1):
            raise subprocess.CalledProcessError(result.returncode, result.args)
        script("provision-host.sh", "--resume-host-provisioning" if result.returncode == 0 else "--fresh-development-host")


class Database:
    def apply(self, m):
        script("initialize-host.sh", m["release"])

    def verify(self, m):
        raise NotImplementedError("Read-only database identity verification not yet qualified")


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


