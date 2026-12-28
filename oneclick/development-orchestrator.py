#!/usr/bin/env python3
"""Development-only orchestration for staged builds, installation and qualification.

The orchestrator never runs the unprivileged build as root, never invokes the
root installer on an unbuilt or unsealed release, serializes privileged work
with the global installer lock, and keeps local backend/MCP qualification an
explicit, separately verifiable transaction. Tunnel, browser-extension and
public plugin/OAuth setup require credentials or user consent and are reported
as pending rather than silently attempted or claimed connected.
"""
import contextlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import resource
import time
import runpy
import stat
import subprocess
import sys
import uuid

NAME = r"[A-Za-z0-9_-]+"
LIMIT = 65536

COMPONENT_NOTES = (
    ("chatgpt", "NOT_QUALIFIED: no ChatGPT client pairing, OAuth, schema refresh or host smoke test "
                "is performed; local backend/MCP qualification is not ChatGPT acceptance"),
    ("tunnel", "NOT_QUALIFIED: use --openai-tunnel prepare RELEASE VERIFIED_ARCHIVE, then securely "
               "configure a separate tunnel ID and restricted runtime key; no live tunnel connectivity is verified"),
    ("browser", "NOT_QUALIFIED: USER_CONSENT_REQUIRED to build/load the extension in the selected "
                "Chrome profile and approve device pairing explicitly"),
    ("plugin", "NOT_QUALIFIED: CREDENTIALS_AND_CONSENT_REQUIRED to configure a public canary "
               "HTTPS/OAuth surface and authorize the client explicitly"),
    ("production", "NOT_QUALIFIED: development-only orchestration; RELEASE_QUALIFIED remains false"),
)


class OrchestrationError(RuntimeError):
    def __init__(self, message, code=65):
        super().__init__(message)
        self.code = code


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_private(path, uid, exact_mode=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid
                or info.st_nlink != 1 or info.st_mode & 0o022
                or (exact_mode is not None and stat.S_IMODE(info.st_mode) != exact_mode)):
            raise OrchestrationError(f"Untrusted file: {path}")
        with os.fdopen(os.dup(fd), "rb") as stream:
            raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise OrchestrationError(f"Oversized file: {path}")
        return raw
    finally:
        os.close(fd)


def wait_for_mcp_readiness(script, env_path, *, timeout=30, retry_interval=1):
    """Wait for authenticated loopback readiness, not just systemd Type=simple.

    Each full protocol probe is bounded by a monotonic outer deadline.
    Only explicit transient connection/service-unavailable outcomes retry.
    Authentication, protocol and configuration failures remain fail closed.
    """
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise OrchestrationError("Timed out waiting for authenticated MCP readiness", 78)
        try:
            result = subprocess.run(
                ["/usr/bin/python3", "-I", str(script), str(env_path)],
                check=False, capture_output=True, text=True, timeout=min(20, remaining),
            )
        except subprocess.TimeoutExpired:
            result = None
        if result is not None:
            if result.returncode == 0:
                if time.monotonic() > deadline:
                    raise OrchestrationError("Timed out waiting for authenticated MCP readiness", 78)
                print("Authenticated MCP readiness passed")
                return
            if result.returncode != 75:
                # The probe never prints credentials or server responses.
                raise OrchestrationError("Non-retryable authenticated MCP readiness failure "
                                         f"(exit {result.returncode})", 65)
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(retry_interval, remaining))


class DevelopmentOrchestrator:
    def __init__(self, base, root="/", root_uid=0, root_gid=0, privileged=None,
                 install_runner=None, systemctl_runner=None, probe=None,
                 verify_installed=None, verify_config=None, fault=lambda point: None):
        self.base = Path(base)
        self.root = Path(root)
        self.root_uid = root_uid
        self.root_gid = root_gid
        self.euid = os.geteuid()
        self.privileged = (self.euid == 0) if privileged is None else bool(privileged)
        self.install_runner = install_runner
        self.systemctl_runner = systemctl_runner
        self.custom_probe = probe
        self.custom_verify_installed = verify_installed
        self.custom_verify_config = verify_config
        self.fault = fault
        self.releases_dir = self.root / "opt/cptr/releases"
        self.state_dir = self.root / "var/lib/cptr-oneclick"
        self.config_dir = self.root / "etc/cptr"
        self.units_dir = self.root / "etc/systemd/system"
        self.global_lock_path = self.root / "var/lib/.cptr-installer.lock"

    # ---- validation and safe file helpers ---------------------------------
    def require_privileged(self):
        if not self.privileged:
            raise OrchestrationError("Development orchestration requires root", 77)

    def require_unprivileged_build(self):
        if self.privileged or self.euid == 0:
            raise OrchestrationError("Release build must not run as root", 77)

    def check_trusted_source(self):
        info = self.base.lstat()
        if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != self.root_uid or info.st_mode & 0o022):
            raise OrchestrationError("Untrusted installer source")
        for entry in self.base.iterdir():
            info = entry.lstat()
            if (stat.S_ISLNK(info.st_mode) or info.st_uid != self.root_uid
                    or info.st_mode & 0o022):
                raise OrchestrationError("Untrusted installer source")

    def resolve_release(self, raw):
        if not isinstance(raw, str) or not raw or not os.path.isabs(raw):
            raise OrchestrationError("Invalid release path", 65)
        lexical = os.path.normpath(raw)
        if lexical != raw:
            raise OrchestrationError("Release path must be normalized", 65)
        path = Path(raw)
        try:
            relative = path.relative_to(self.root)
        except ValueError as error:
            raise OrchestrationError("Release path outside development layout", 65) from error
        if not re.fullmatch(r"opt/cptr/releases/" + NAME, relative.as_posix()):
            raise OrchestrationError("Release path is not under /opt/cptr/releases", 65)
        return path

    def _check_no_symlink_chain(self, path):
        current = self.root
        for part in path.relative_to(self.root).parts:
            current = current / part
            if os.path.lexists(current) and stat.S_ISLNK(current.lstat().st_mode):
                raise OrchestrationError(f"Symlink in trusted path: {current}")

    def check_release_parents(self, release, owner_uid):
        for path in (self.root / "opt", self.root / "opt/cptr"):
            info = path.lstat()
            if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
                    or info.st_uid != self.root_uid or info.st_mode & 0o022):
                raise OrchestrationError("Untrusted release parent")
        parent = release.parent
        info = parent.lstat()
        if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != owner_uid or info.st_mode & 0o022):
            raise OrchestrationError("Untrusted /opt/cptr/releases directory")
        self._check_no_symlink_chain(release)

    def require_state_dir(self):
        info = self.state_dir.lstat()
        if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != self.root_uid or stat.S_IMODE(info.st_mode) != 0o700):
            raise OrchestrationError("Host state directory is not trustedly provisioned", 66)
        self._check_no_symlink_chain(self.state_dir)

    def read_manifest(self, path, require_root_owned=True):
        path = Path(path)
        if require_root_owned:
            raw = read_private(path, self.root_uid)
        else:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except OSError as error:
                raise OrchestrationError("Cannot read release manifest", 65) from error
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT:
                    raise OrchestrationError("Untrusted release manifest", 65)
                raw = os.read(fd, LIMIT + 1)
            finally:
                os.close(fd)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise OrchestrationError("Release manifest is not UTF-8", 65) from error
        values = {}
        for line in text.splitlines():
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                raise OrchestrationError("Malformed release manifest line", 65)
            key, value = line.split("=", 1)
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or key in values:
                raise OrchestrationError("Invalid or duplicate release manifest key", 65)
            values[key] = value
        required = ("BACKEND_SHA", "PLUGIN_SHA", "EXTENSION_SHA")
        for key in required:
            if key not in values or not re.fullmatch(r"[0-9a-f]{40}", values[key]):
                raise OrchestrationError(f"Invalid release manifest field: {key}", 65)
        if values.get("RELEASE_QUALIFIED", "false") != "false":
            raise OrchestrationError("Development orchestration requires RELEASE_QUALIFIED=false", 65)
        if any(key == "LOCAL_SOURCE_BUNDLES" or key.endswith("_BUNDLE_SHA256")
               for key in values):
            try:
                helper = runpy.run_path(str(self.base / "local-source-bundle.py"))
                helper["bundle_binding"](values)
            except (OSError, ValueError) as error:
                raise OrchestrationError("Invalid local development source binding", 65) from error
        return values

    @staticmethod
    def _tuple_from_pins(pins):
        return " ".join(pins[key] for key in ("BACKEND_SHA", "PLUGIN_SHA", "EXTENSION_SHA"))

    def _read_bounded_with_info(self, path, uid, allowed_uids, max_size):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid not in allowed_uids or info.st_mode & 0o022
                    or info.st_size > max_size):
                raise OrchestrationError(f"Untrusted file: {path}", 65)
            raw = os.read(fd, max_size + 1)
            if len(raw) > max_size:
                raise OrchestrationError(f"Oversized file: {path}", 65)
            return raw, info
        finally:
            os.close(fd)

    def _read_bounded(self, path, uid, allowed_uids, max_size):
        return self._read_bounded_with_info(path, uid, allowed_uids, max_size)[0]

    def verify_marker_and_status(self, release, pins, allowed_uids):
        marker = release / "build-complete"
        try:
            marker_info = marker.lstat()
        except FileNotFoundError as error:
            raise OrchestrationError("Release build is not complete", 66) from error
        if stat.S_ISLNK(marker_info.st_mode):
            raise OrchestrationError("Untrusted release marker", 65)
        try:
            raw, opened_marker = self._read_bounded_with_info(
                marker, self.root_uid, allowed_uids, 4096)
        except FileNotFoundError as error:
            raise OrchestrationError("Release build is not complete", 66) from error
        if self._identity(opened_marker) != self._identity(marker_info):
            raise OrchestrationError("Release marker changed during verification", 65)
        try:
            tokens = raw.decode("utf-8").split()
        except UnicodeDecodeError as error:
            raise OrchestrationError("Invalid release marker", 65) from error
        expected = [pins[key] for key in ("BACKEND_SHA", "PLUGIN_SHA", "EXTENSION_SHA")]
        if tokens != expected:
            raise OrchestrationError("Release tuple mismatch", 65)
        status = release.parent / (release.name + ".status.json")
        try:
            status_raw, status_info = self._read_bounded_with_info(
                status, self.root_uid, allowed_uids, LIMIT)
        except FileNotFoundError as error:
            raise OrchestrationError("Missing build supervision receipt", 66) from error
        try:
            receipt = json.loads(status_raw)
        except (ValueError, json.JSONDecodeError) as error:
            raise OrchestrationError("Invalid build supervision receipt", 65) from error
        if (not isinstance(receipt, dict) or receipt.get("state") != "finished"
                or receipt.get("exit_code") != 0):
            raise OrchestrationError("Build supervision did not record success", 66)
        return marker_info, status_info

    def verify_built_artifacts(self, release):
        release_resolved = release.resolve(strict=True)
        for relative, executable in (
            ("computer/.venv/bin/python", True),
            ("computer/.venv/bin/cptr", True),
            ("plugin/dist/server/index.js", False),
        ):
            path = release.joinpath(*relative.split("/"))
            try:
                resolved = path.resolve(strict=True)
            except (FileNotFoundError, OSError) as error:
                raise OrchestrationError(f"Missing built artifact: {relative}", 66) from error
            try:
                resolved.relative_to(release_resolved)
            except ValueError as error:
                raise OrchestrationError("Built artifact escapes release", 65) from error
            info = resolved.stat()
            if not stat.S_ISREG(info.st_mode):
                raise OrchestrationError(f"Built artifact is not a regular file: {relative}", 65)
            if executable and not info.st_mode & 0o111:
                raise OrchestrationError(f"Built artifact is not executable: {relative}", 65)

    def _contained_link(self, path, release):
        raw = os.readlink(path)
        target = Path(raw)
        if target.is_absolute():
            try:
                parts = target.relative_to(release).parts
            except ValueError as error:
                raise OrchestrationError("External release symlink", 65) from error
            stack = []
        else:
            parts = target.parts
            stack = list(path.parent.relative_to(release).parts)
        for part in parts:
            if part == "..":
                if not stack:
                    raise OrchestrationError("External release symlink", 65)
                stack.pop()
            elif part not in ("", "."):
                stack.append(part)
            if stack and stack[0] in ("bundle", ".prepare.lock"):
                raise OrchestrationError("Release symlink targets excluded resource", 65)
        try:
            resolved = path.resolve(strict=True).relative_to(release.resolve())
        except (ValueError, OSError) as error:
            raise OrchestrationError("External release symlink", 65) from error
        if not resolved.parts or resolved.parts[0] in ("bundle", ".prepare.lock"):
            raise OrchestrationError("Release symlink targets excluded resource", 65)
        return raw

    def scan_release_for_seal(self, release, root_owner):
        root_info = release.lstat()
        if (stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(root_info.st_mode)
                or root_info.st_mode & 0o022):
            raise OrchestrationError("Untrusted release directory")
        entries = []
        stack = [release]
        while stack:
            directory = stack.pop()
            with os.scandir(directory) as iterator:
                names = sorted(item.name for item in iterator)
            for name in names:
                path = directory / name
                info = path.lstat()
                if stat.S_ISLNK(info.st_mode):
                    self._contained_link(path, release)
                    entries.append((path, info, "symlink"))
                    continue
                if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    raise OrchestrationError("Unsupported release resource")
                if info.st_mode & 0o022:
                    raise OrchestrationError("Writable release resource")
                if path == release / ".prepare.lock":
                    if (info.st_uid != self.root_uid or stat.S_IMODE(info.st_mode) != 0o600
                            or info.st_nlink != 1 or info.st_size != 0):
                        raise OrchestrationError("Untrusted prepare lock", 65)
                    entries.append((path, info, "preserve"))
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if path == release / "bundle":
                        entries.append((path, info, "bundle"))
                        continue
                    entries.append((path, info, "dir"))
                    stack.append(path)
                else:
                    entries.append((path, info, "file"))
        owners = {root_info.st_uid} | {info.st_uid for _, info, _ in entries}
        nonroot = owners - {self.root_uid}
        builder_uid = None
        if nonroot:
            if len(nonroot) != 1:
                raise OrchestrationError("Mixed untrusted release ownership")
            builder_uid = next(iter(nonroot))
            if builder_uid == 0:
                raise OrchestrationError("Untrusted release ownership")
            try:
                account = pwd.getpwuid(builder_uid)
            except KeyError as error:
                raise OrchestrationError("Unknown release owner", 65) from error
            if account.pw_name in ("root", "cptr"):
                raise OrchestrationError("Unsafe release owner", 65)
        allowed = {self.root_uid} | ({builder_uid} if builder_uid is not None else set())
        if root_info.st_uid not in allowed:
            raise OrchestrationError("Foreign release directory owner")
        for _, info, _ in entries:
            if info.st_uid not in allowed:
                raise OrchestrationError("Foreign release resource")
        return entries, builder_uid

    @staticmethod
    def _identity(info):
        return (info.st_dev, info.st_ino)

    @staticmethod
    def _sealed_mode(mode, is_dir):
        # Never preserve setuid/setgid bits while sealing privileged files.
        mode &= ~(0o022 | stat.S_ISUID | stat.S_ISGID)
        if is_dir:
            return mode | 0o555
        result = mode | 0o444
        if mode & 0o111:
            result |= 0o111
        return result

    def _verify_opened(self, fd, info, path, is_dir):
        opened = os.fstat(fd)
        expected = stat.S_ISDIR if is_dir else stat.S_ISREG
        if (self._identity(opened) != self._identity(info)
                or not expected(opened.st_mode)):
            raise OrchestrationError(
                f"Release resource changed before sealing: {path}", 65)
        return opened

    def _confirm_entry(self, parent_fd, name, info, path):
        try:
            current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except OSError as error:
            raise OrchestrationError(
                f"Release resource changed during sealing: {path}", 65) from error
        if self._identity(current) != self._identity(info):
            raise OrchestrationError(
                f"Release resource changed during sealing: {path}", 65)

    def _open_entry_for_seal(self, parent_fd, name, info, path, is_dir):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
        if is_dir:
            flags |= os.O_DIRECTORY
        else:
            flags |= os.O_NONBLOCK
        try:
            fd = os.open(name, flags, dir_fd=parent_fd)
        except OSError as error:
            raise OrchestrationError(
                f"Release resource changed before sealing: {path}", 65) from error
        try:
            self._verify_opened(fd, info, path, is_dir)
        except BaseException:
            os.close(fd)
            raise
        return fd

    def _seal_fd(self, fd, info, path, is_dir, parent_fd, name):
        self._verify_opened(fd, info, path, is_dir)
        os.fchown(fd, self.root_uid, self.root_gid)
        target = self._sealed_mode(stat.S_IMODE(info.st_mode), is_dir)
        if stat.S_IMODE(info.st_mode) != target:
            os.fchmod(fd, target)
        sealed = os.fstat(fd)
        if (sealed.st_uid != self.root_uid or sealed.st_gid != self.root_gid
                or stat.S_IMODE(sealed.st_mode) != target):
            raise OrchestrationError(f"Could not seal release resource: {path}", 65)
        self._confirm_entry(parent_fd, name, info, path)
        self.fault("after-seal:" + str(path))

    def _seal_regular_at(self, parent_fd, name, info, path):
        fd = self._open_entry_for_seal(parent_fd, name, info, path, False)
        try:
            self._seal_fd(fd, info, path, False, parent_fd, name)
        finally:
            os.close(fd)

    def _seal_symlink_at(self, parent_fd, name, info, path):
        try:
            named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except OSError as error:
            raise OrchestrationError(
                f"Release resource changed before sealing: {path}", 65) from error
        if (self._identity(named) != self._identity(info)
                or not stat.S_ISLNK(named.st_mode)):
            raise OrchestrationError(
                f"Release resource changed before sealing: {path}", 65)
        try:
            os.chown(name, self.root_uid, self.root_gid,
                     dir_fd=parent_fd, follow_symlinks=False)
        except OSError as error:
            raise OrchestrationError(
                f"Release resource changed during sealing: {path}", 65) from error
        self._confirm_entry(parent_fd, name, info, path)
        self.fault("after-seal:" + str(path))

    def _seal_directory(self, fd, path, info, children, parent_fd, name):
        self._seal_fd(fd, info, path, True, parent_fd, name)
        for child_path, child_info, child_kind in children.get(path, ()):
            if child_kind in ("preserve", "bundle"):
                continue
            self.fault("before-seal:" + str(child_path))
            if child_kind == "dir":
                child_fd = self._open_entry_for_seal(
                    fd, child_path.name, child_info, child_path, True)
                try:
                    self._seal_directory(
                        child_fd, child_path, child_info, children, fd, child_path.name)
                finally:
                    os.close(child_fd)
            elif child_kind == "file":
                self._seal_regular_at(fd, child_path.name, child_info, child_path)
            elif child_kind == "symlink":
                self._seal_symlink_at(fd, child_path.name, child_info, child_path)
            else:
                raise OrchestrationError("Unsupported release resource", 65)
        os.fsync(fd)

    def validate_sealed_release(self, release, pins):
        self.check_release_parents(release, self.root_uid)
        try:
            info = release.lstat()
        except FileNotFoundError as error:
            raise OrchestrationError("Release directory does not exist", 66) from error
        if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != self.root_uid or info.st_mode & 0o022):
            raise OrchestrationError("Release is not trustedly sealed", 65)
        evidence = self.state_dir / ("sealed-prebuilt-" + release.name)
        if os.path.lexists(evidence):
            stage_name = self._read_bounded(evidence, self.root_uid, {self.root_uid}, 128).decode("ascii")
            self.verify_prebuilt_stage(self.state_dir / stage_name, release, published=True)
        else:
            self.verify_marker_and_status(release, pins, {self.root_uid})
        self.verify_built_artifacts(release)
        bundle = release / "bundle"
        if os.path.lexists(bundle):
            binfo = bundle.lstat()
            if (stat.S_ISLNK(binfo.st_mode) or not stat.S_ISDIR(binfo.st_mode)
                    or binfo.st_uid != self.root_uid or binfo.st_mode & 0o022):
                raise OrchestrationError("Untrusted existing bundle", 65)
        try:
            digest = self.adapter_module().artifact_digest(release, self.root_uid)
        except (OSError, ValueError) as error:
            raise OrchestrationError(f"Release content binding failed: {error}", 65) from error
        return digest

    # ---- helper modules and global lock -----------------------------------
    def _load_path(self, name, filename):
        path = self.base / filename
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def adapter_module(self):
        return self._load_path("cptr_installer_resource_adapters",
                               "installer-resource-adapters.py")

    def coordinator_core(self):
        return runpy.run_path(str(self.base / "installer-coordinator.py"))

    def global_lock_module(self):
        return runpy.run_path(str(self.base / "global-installer-lock.py"))

    @contextlib.contextmanager
    def global_lock(self):
        lock = self.global_lock_module()
        try:
            with lock["locked"](self.global_lock_path) as fd:
                yield lock["KEY"], fd
        except BlockingIOError as error:
            raise OrchestrationError("Another privileged installer operation is active", 75) from error

    def manifest_binding(self, release, node, node_digest, uv_digest):
        pins = self.read_manifest(self.base / "releases.env", require_root_owned=True)
        if not isinstance(node, str) or not re.fullmatch(r"22\.[0-9]+\.[0-9]+", node):
            raise OrchestrationError("Invalid Node version", 65)
        for label, value in (("Node digest", node_digest), ("UV digest", uv_digest)):
            if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
                raise OrchestrationError(f"Invalid {label}", 65)
        digest = self.validate_sealed_release(release, pins)
        return {
            "release": "/opt/cptr/releases/" + release.name,
            "node": node,
            "node_digest": node_digest,
            "uv_digest": uv_digest,
            "release_tuple": self._tuple_from_pins(pins),
            "artifact_digest": digest,
        }

    def installer_phase(self, binding):
        core = self.coordinator_core()
        class Unused:
            def apply(self, manifest):
                raise OrchestrationError("Unexpected write during installer status", 65)
            def verify(self, manifest):
                raise OrchestrationError("Unexpected verification during status", 65)
        adapters = {name: Unused() for name in core["STEPS"]}
        try:
            return core["Installer"](self.state_dir, binding, adapters).run("status")
        except core["InstallerError"] as error:
            raise OrchestrationError(str(error), 65) from error
        except BlockingIOError as error:
            raise OrchestrationError("Installer state is locked", 75) from error

    # ---- build (unprivileged) ---------------------------------------------
    def build(self, release_raw, manifest_path):
        self.require_unprivileged_build()
        release = self.resolve_release(release_raw)
        self._check_no_symlink_chain(release)
        parent = release.parent
        try:
            parent_info = parent.lstat()
        except FileNotFoundError as error:
            raise OrchestrationError("Release parent does not exist", 66) from error
        if (stat.S_ISLNK(parent_info.st_mode) or not stat.S_ISDIR(parent_info.st_mode)
                or parent_info.st_uid not in (0, self.euid)
                or (parent_info.st_mode & 0o022 and not parent_info.st_mode & stat.S_ISVTX)
                or not os.access(parent, os.W_OK | os.X_OK)):
            raise OrchestrationError("Release parent is not writable by the build account", 73)
        pins = self.read_manifest(manifest_path, require_root_owned=False)
        if os.path.lexists(release) or os.path.lexists(release.parent / (release.name + ".status.json")):
            raise OrchestrationError("Release build target already exists", 73)
        inherited = os.environ.get("CPTR_BUILD_PARENT_FD")
        fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW) if inherited is None else int(inherited)
        try:
            actual, named = os.fstat(fd), parent.lstat()
            if not stat.S_ISDIR(actual.st_mode) or (actual.st_dev, actual.st_ino) != (named.st_dev, named.st_ino):
                raise OrchestrationError("Invalid build-parent descriptor", 73)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise OrchestrationError("Another staged build is active", 75) from error
            if os.path.lexists(release) or os.path.lexists(release.parent / (release.name + ".status.json")):
                raise OrchestrationError("Release build target already exists", 73)
            self.fault("before-build")
            self._build_lock_fd = fd
            try:
                code = self.run_build(release, manifest_path)
            finally:
                self._build_lock_fd = None
            if code != 0:
                raise OrchestrationError(
                    "Supervised release build failed",
                    code if isinstance(code, int) and 1 <= code <= 125 else 65,
                )
            self.fault("after-build")
            self.verify_marker_and_status(release, pins, {self.euid})
            self.verify_built_artifacts(release)
            self.scan_build_output(release)
            return "built"
        finally:
            os.close(fd)

    def run_build(self, release, manifest_path):
        kwargs = {}
        lock_fd = getattr(self, "_build_lock_fd", None)
        if lock_fd is not None:
            # Keep the release-parent lock alive if the orchestrator dies
            # while the supervised build child is still running.
            kwargs["pass_fds"] = (lock_fd,)
        result = subprocess.run(
            ["/bin/bash", str(self.base / "build-release.sh"), str(release), str(manifest_path)],
            **kwargs,
        )
        return result.returncode

    def scan_build_output(self, release):
        info = release.lstat()
        if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != self.euid or info.st_mode & 0o022):
            raise OrchestrationError("Untrusted build output")
        stack = [release]
        while stack:
            directory = stack.pop()
            with os.scandir(directory) as iterator:
                names = sorted(item.name for item in iterator)
            for name in names:
                path = directory / name
                info = path.lstat()
                if info.st_uid != self.euid:
                    raise OrchestrationError("Foreign build output resource")
                if stat.S_ISLNK(info.st_mode):
                    self._contained_link(path, release)
                    continue
                if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    raise OrchestrationError("Unsupported build output resource")
                if info.st_mode & 0o022:
                    raise OrchestrationError("Writable build output resource")
                if stat.S_ISDIR(info.st_mode):
                    stack.append(path)

    # ---- seal (root) -------------------------------------------------------
    def prepare_prebuilt(self, release_raw, manifest_raw, signature):
        """Stage authenticated prebuilt content under the installer lock.
        This is not source-build sealing or authorization to activate.
        """
        self.require_privileged()
        self.check_trusted_source()
        release = self.resolve_release(release_raw)
        with self.global_lock():
            self.require_state_dir()
            self.check_release_parents(release, self.root_uid)
            if os.path.lexists(release):
                raise OrchestrationError("Release already exists", 65)
            pins = self.read_manifest(self.base / "releases.env", require_root_owned=True)
            public_key, _ = self._read_bounded_with_info(
                self.base / "prebuilt-trust.pem", self.root_uid, {self.root_uid}, LIMIT)
            key_digest, _ = self._read_bounded_with_info(
                self.base / "prebuilt-trust.sha256", self.root_uid, {self.root_uid}, 128)
            staging = self.state_dir / ("prebuilt-" + uuid.uuid4().hex)
            staging.mkdir(mode=0o700)
            cache = self.state_dir / "prebuilt-cache"
            cache.mkdir(mode=0o700, exist_ok=True)
            info = cache.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != self.root_uid or stat.S_IMODE(info.st_mode) != 0o700:
                raise OrchestrationError("Untrusted prebuilt cache")
            sync_dir(self.state_dir)
            candidate = staging / "release"
            downloader = self._load_path("cptr_artifact_download", "artifact-download.py")
            result = downloader.prepare_authenticated(
                cache, candidate, manifest_raw, signature, public_key,
                key_digest.decode("ascii").strip(),
                {name.lower().removesuffix("_sha"): value for name, value in pins.items()
                 if name in ("BACKEND_SHA", "PLUGIN_SHA", "EXTENSION_SHA")},
                max_bytes=16 * 1024**3)
            self.verify_built_artifacts(candidate)
            # Prepared distributions must not impersonate a source build or
            # carry installer-generated resources excluded from content binding.
            for reserved in ("build-complete", "bundle", ".prepare.lock"):
                if os.path.lexists(candidate / reserved):
                    raise OrchestrationError("Reserved prebuilt resource: " + reserved, 65)
            content_digest = self.adapter_module().artifact_digest(candidate, self.root_uid)
            for name, data in (("manifest.json", manifest_raw), ("manifest.sig", signature),
                               ("preparation.json", json.dumps({**result, "requested_release": str(release),
                                "provenance": "authenticated_prebuilt", "artifact_digest": content_digest}).encode())):
                with (staging / name).open("xb") as stream:
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
            sync_dir(staging)
            sync_dir(self.state_dir)
            return str(staging)

    def verify_prebuilt_stage(self, staging, release, published=False):
        """Reauthenticate protected preparation evidence before publication."""
        staging = Path(staging)
        info = staging.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != self.root_uid or stat.S_IMODE(info.st_mode) != 0o700:
            raise OrchestrationError("Untrusted prebuilt stage", 65)
        if staging.parent != self.state_dir or not re.fullmatch(r"prebuilt-[0-9a-f]{32}", staging.name):
            raise OrchestrationError("Invalid prebuilt stage path", 65)
        def read(path, limit):
            return self._read_bounded(path, self.root_uid, {self.root_uid}, limit)
        raw = read(staging / "manifest.json", LIMIT)
        signature = read(staging / "manifest.sig", 16384)
        public_key = read(self.base / "prebuilt-trust.pem", LIMIT)
        key_digest = read(self.base / "prebuilt-trust.sha256", 128).decode("ascii").strip()
        pins = self.read_manifest(self.base / "releases.env", require_root_owned=True)
        manifest = self._load_path("cptr_artifact_manifest", "artifact-manifest.py")
        manifest.authenticate(raw, signature, public_key, key_digest, manifest.host_platform(),
            {name.lower().removesuffix("_sha"): value for name,value in pins.items()
             if name in ("BACKEND_SHA","PLUGIN_SHA","EXTENSION_SHA")})
        import hashlib
        receipt = json.loads(read(staging / "preparation.json", LIMIT), object_pairs_hook=manifest.unique)
        if receipt.get("provenance") != "authenticated_prebuilt" or receipt.get("state") != "prepared_unsealed" or receipt.get("requested_release") != str(release) or receipt.get("manifest_sha256") != hashlib.sha256(raw).hexdigest():
            raise OrchestrationError("Prebuilt receipt mismatch", 65)
        candidate = release if published else staging / "release"
        if os.path.lexists(candidate / "build-complete"):
            raise OrchestrationError("Mixed release provenance", 65)
        self.verify_built_artifacts(candidate)
        if self.adapter_module().artifact_digest(candidate, self.root_uid) != receipt.get("artifact_digest"):
            raise OrchestrationError("Prebuilt content mismatch", 65)
        return receipt

    def publish_prebuilt(self, staging, release_raw):
        """Publish verified content without replacing an existing release.
        Publication alone does not authorize installation or activation.
        """
        import ctypes
        import errno
        import shutil
        self.require_privileged()
        self.check_trusted_source()
        release = self.resolve_release(release_raw)
        with self.global_lock():
            self.require_state_dir()
            self.check_release_parents(release, self.root_uid)
            staging = Path(staging)
            evidence = self.state_dir / ("sealed-prebuilt-" + release.name)
            # A crash after rename can leave a complete release and durable intent.
            # Only the exact authenticated intent may be replayed; never replace.
            if os.path.lexists(release):
                if not os.path.lexists(evidence):
                    raise FileExistsError(str(release))
                if self._read_bounded(evidence, self.root_uid, {self.root_uid}, 128).decode("ascii") != staging.name:
                    raise FileExistsError(str(release))
                self.verify_prebuilt_stage(staging, release, published=True)
                sync_dir(release.parent)
                sync_dir(staging)
                sync_dir(self.state_dir)
                return str(release)
            receipt = self.verify_prebuilt_stage(staging, release)
            candidate = staging / "release"
            # Keep the protected evidence outside the release content digest.
            if os.path.lexists(evidence):
                if self._read_bounded(evidence, self.root_uid, {self.root_uid}, 128).decode("ascii") != staging.name:
                    raise OrchestrationError("Conflicting publication intent", 65)
            else:
                with evidence.open("xb") as stream:
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(staging.name.encode("ascii"))
                    stream.flush()
                    os.fsync(stream.fileno())
                sync_dir(self.state_dir)
            publication = candidate
            if candidate.stat().st_dev != release.parent.stat().st_dev:
                # Cross-filesystem copy cannot safely relocate absolute links.
                # Relative symlinks retain their meaning inside the new root;
                # absolute ones must be rejected until explicit remapping exists.
                space = os.statvfs(release.parent)
                block = max(1, space.f_frsize or space.f_bsize)
                # Account for allocated regular-file blocks plus a conservative
                # per-entry metadata block under the held global installer lock.
                required = block
                for path in candidate.rglob("*"):
                    info = path.lstat()
                    if stat.S_ISLNK(info.st_mode) and os.path.isabs(os.readlink(path)):
                        raise OrchestrationError("Absolute link is not relocatable", 65)
                    required += block
                    if stat.S_ISREG(info.st_mode):
                        required += ((info.st_size + block - 1) // block) * block
                if space.f_bavail * block < required:
                    raise OrchestrationError("Insufficient cross-device publication space", 73)
                # Copy only into an unpublished, private path on the target
                # filesystem. A crash must never expose an incomplete release.
                publication = release.parent / (".prebuilt-" + uuid.uuid4().hex)
                def copy_regular(source, destination):
                    info = os.lstat(source)
                    if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.root_uid
                            or info.st_nlink != 1 or info.st_mode & 0o022):
                        raise OrchestrationError("Unsafe source during cross-device copy", 65)
                    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
                    try:
                        current = os.fstat(source_fd)
                        if self._identity(current) != self._identity(info):
                            raise OrchestrationError("Source changed during cross-device copy", 65)
                        target_fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                                            stat.S_IMODE(info.st_mode))
                        try:
                            while True:
                                chunk = os.read(source_fd, 1024 * 1024)
                                if not chunk:
                                    break
                                view = memoryview(chunk)
                                while view:
                                    n = os.write(target_fd, view)
                                    if n <= 0:
                                        raise OSError(errno.EIO, "Short copy write")
                                    view = view[n:]
                            os.fchmod(target_fd, stat.S_IMODE(info.st_mode))
                            os.fsync(target_fd)
                        finally:
                            os.close(target_fd)
                    finally:
                        os.close(source_fd)
                shutil.copytree(candidate, publication, symlinks=True, copy_function=copy_regular)
                for path in candidate.rglob("*"):
                    if path.is_symlink():
                        target = publication / path.relative_to(candidate)
                        if target.readlink().as_posix() != path.readlink().as_posix():
                            raise OrchestrationError("Cross-device symlink changed", 65)
                for parent, dirs, _ in os.walk(publication, followlinks=False, topdown=False):
                    sync_dir(Path(parent))
                sync_dir(publication)
                sync_dir(release.parent)
                self.verify_built_artifacts(publication)
                if self.adapter_module().artifact_digest(publication, self.root_uid) != receipt["artifact_digest"]:
                    raise OrchestrationError("Cross-device digest mismatch", 65)
            if self.adapter_module().artifact_digest(candidate, self.root_uid) != receipt["artifact_digest"]:
                raise OrchestrationError("Authenticated source changed before publication", 65)
            if publication != candidate:
                if self.adapter_module().artifact_digest(publication, self.root_uid) != receipt["artifact_digest"]:
                    raise OrchestrationError("Cross-device copy changed before publication", 65)
            src = os.open(publication.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                dst = os.open(release.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    libc = ctypes.CDLL(None, use_errno=True)
                    if libc.renameat2(src, os.fsencode(publication.name), dst, os.fsencode(release.name), 1):
                        error = ctypes.get_errno()
                        raise OSError(error, os.strerror(error))
                    os.fsync(dst)
                    os.fsync(src)
                finally:
                    os.close(dst)
            finally:
                os.close(src)
            self.verify_prebuilt_stage(staging, release, published=True)
            return str(release)

    def seal(self, release_raw, manifest_path=None):
        self.require_privileged()
        release = self.resolve_release(release_raw)
        self.check_trusted_source()
        manifest = Path(manifest_path) if manifest_path else self.base / "releases.env"
        pins = self.read_manifest(manifest, require_root_owned=True)
        with self.global_lock() as (key, fd):
            parent_fd = os.open(release.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(parent_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self._seal_transaction(release, pins, key, fd)
            finally:
                os.close(parent_fd)

    def _seal_transaction(self, release, pins, key, fd):
        self._check_no_symlink_chain(release)
        try:
            root_info = release.lstat()
            parent_info = release.parent.lstat()
        except FileNotFoundError as error:
            raise OrchestrationError("Release directory does not exist", 66) from error
        entries, builder_uid = self.scan_release_for_seal(release, self.root_uid)
        allowed = {self.root_uid} | ({builder_uid} if builder_uid is not None else set())
        marker_info, status_info = self.verify_marker_and_status(release, pins, allowed)
        marker = release / "build-complete"
        markers = [(info, kind) for path, info, kind in entries if path == marker]
        if (len(markers) != 1 or markers[0][1] != "file"
                or self._identity(markers[0][0]) != self._identity(marker_info)):
            raise OrchestrationError("Release marker changed during verification", 65)
        self.verify_built_artifacts(release)
        parent_owner = self.root_uid
        # Builds may temporarily own the releases directory. Only restore that
        # exact delegated directory, and only if it holds just this build and
        # its supervision receipt; never touch other entries. This remains true
        # when a crash happened after all release entries were sealed but before
        # the parent ownership was restored (builder_uid is then absent).
        delegated_owner = builder_uid
        if delegated_owner is None and parent_info.st_uid != self.root_uid:
            try:
                account = pwd.getpwuid(parent_info.st_uid)
            except KeyError as error:
                raise OrchestrationError("Unknown release parent owner", 65) from error
            if (account.pw_name in ("root", "cptr")
                    or account.pw_uid == self.root_uid):
                raise OrchestrationError("Unsafe release parent owner", 65)
            delegated_owner = parent_info.st_uid
        if delegated_owner is not None and parent_info.st_uid == delegated_owner:
            entries_names = {item.name for item in release.parent.iterdir()}
            if not entries_names <= {release.name, release.name + ".status.json"}:
                raise OrchestrationError("Delegated release parent contains unexpected entries", 65)
            if builder_uid is not None and delegated_owner != builder_uid:
                raise OrchestrationError("Release parent ownership mismatch", 65)
            parent_owner = delegated_owner
        self.check_release_parents(release, parent_owner)
        children = {}
        for path, info, kind in entries:
            children.setdefault(path.parent, []).append((path, info, kind))
        for values in children.values():
            values.sort(key=lambda item: item[0].name)
        try:
            parent_fd = os.open(
                release.parent,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
            )
        except OSError as error:
            raise OrchestrationError("Release parent changed before sealing", 65) from error
        try:
            opened_parent = os.fstat(parent_fd)
            if (self._identity(opened_parent) != self._identity(parent_info)
                    or not stat.S_ISDIR(opened_parent.st_mode)
                    or opened_parent.st_uid != parent_owner
                    or opened_parent.st_mode & 0o022):
                raise OrchestrationError("Release parent changed before sealing", 65)
            self.fault("before-seal:" + str(release))
            release_fd = self._open_entry_for_seal(
                parent_fd, release.name, root_info, release, True)
            try:
                self._seal_directory(
                    release_fd, release, root_info, children, parent_fd, release.name)
            finally:
                os.close(release_fd)
            status = release.parent / (release.name + ".status.json")
            self.fault("before-seal:" + str(status))
            self._seal_regular_at(parent_fd, status.name, status_info, status)
            os.fsync(parent_fd)
            self.fault("before-parent-restore")
            if parent_owner != self.root_uid:
                os.fchown(parent_fd, self.root_uid, self.root_gid)
                os.fchmod(parent_fd, 0o755)
                restored = os.fstat(parent_fd)
                if (restored.st_uid != self.root_uid or restored.st_gid != self.root_gid
                        or stat.S_IMODE(restored.st_mode) != 0o755):
                    raise OrchestrationError(
                        "Could not restore delegated release parent", 65)
                current_parent = release.parent.lstat()
                if self._identity(current_parent) != self._identity(parent_info):
                    raise OrchestrationError(
                        "Release parent changed during sealing", 65)
                os.fsync(parent_fd)
                sync_dir(self.root / "opt/cptr")
                parent_owner = self.root_uid
        finally:
            os.close(parent_fd)
        self.fault("sealed")
        digest = self.validate_sealed_release(release, pins)
        return "sealed"

    def development_pipeline(self, mode, release_raw, node, node_digest, uv_digest,
                             bootstrap=None, builder=None, sealer=None, qualify_local=False):
        """Ordered development stages; never elevate the build or pair external clients.

        The public production-safe dispatcher must supply the separate host/bootstrap,
        builder and sealer execution identities. Stage evidence is revalidated on resume.
        Qualification is an explicit opt-in; fresh never activates services by default.
        """
        if mode not in ("fresh", "resume", "status", "verify"):
            raise OrchestrationError("Invalid development mode", 64)
        release = self.resolve_release(release_raw)
        if mode in ("status", "verify"):
            return self.development_entry(mode, str(release), node, node_digest, uv_digest)
        if not self.privileged:
            raise OrchestrationError("Development pipeline controller requires root", 77)
        if mode == "fresh":
            if bootstrap is None or builder is None or sealer is None:
                raise OrchestrationError("Fresh pipeline requires isolated bootstrap, build and seal stages", 64)
            # No host changes on a repeated fresh request.
            if os.path.lexists(release) or os.path.lexists(
                release.with_name(release.name + ".status.json")
            ):
                raise OrchestrationError("Release already exists; resume explicitly", 73)
            self.timed_stage("bootstrap", bootstrap)
            self.timed_stage("build", builder, str(release), str(self.base / "releases.env"))
            self.timed_stage("seal", sealer, str(release))
        elif sealer is not None and os.path.lexists(release):
            # Resume partially completed sealing without rebuilding a live release.
            self.timed_stage("seal", sealer, str(release))
        # Refuse the install before any adapter if the immutable release is absent.
        phase = self.timed_stage("install", self.install, mode, str(release), node, node_digest, uv_digest)
        result = "install=" + phase
        if qualify_local:
            stage = self.timed_stage("qualify", self.qualify, "fresh" if mode == "fresh" else "resume",
                                 str(release), node, node_digest, uv_digest)
            result += "\nlocal_backend_mcp=" + stage
        return result + "\n" + self.report(str(release), node, node_digest, uv_digest)

    def timed_stage(self, name, operation, *args):
        """Emit observational metrics without changing transaction decisions."""
        start = time.monotonic_ns()
        cpu = resource.getrusage(resource.RUSAGE_SELF)
        children = resource.getrusage(resource.RUSAGE_CHILDREN)
        outcome = "failed"
        try:
            result = operation(*args)
            outcome = "completed"
            return result
        finally:
            end = resource.getrusage(resource.RUSAGE_SELF)
            child_end = resource.getrusage(resource.RUSAGE_CHILDREN)
            metrics = {"stage": name, "outcome": outcome,
                       "elapsed_ns": time.monotonic_ns() - start,
                       "cpu_seconds": end.ru_utime + end.ru_stime - cpu.ru_utime - cpu.ru_stime
                           + child_end.ru_utime + child_end.ru_stime - children.ru_utime - children.ru_stime,
                       "block_inputs": end.ru_inblock - cpu.ru_inblock + child_end.ru_inblock - children.ru_inblock,
                       "block_outputs": end.ru_oublock - cpu.ru_oublock + child_end.ru_oublock - children.ru_oublock}
            try:
                print("CPTR_STAGE_METRICS " + json.dumps(metrics, sort_keys=True), file=sys.stderr)
            except OSError:
                pass

    def development_entry(self, mode, release_raw, node, node_digest, uv_digest):
        """Safe unified entry for an already built and sealed release.

        This entry does not silently promote or seal untrusted build artifacts.
        Build and seal retain separate Unix identities, and the installer
        decision journal remains authoritative for fresh/resume/verify.
        """
        if mode not in ("fresh", "resume", "status", "verify"):
            raise OrchestrationError("Invalid development mode", 64)
        if mode == "status":
            return self.timed_stage("report", self.report, release_raw, node, node_digest, uv_digest)
        if mode == "fresh":
            installed = self.timed_stage("install_fresh", self.install, "fresh", release_raw, node, node_digest, uv_digest)
        elif mode == "resume":
            installed = self.timed_stage("install_resume", self.install, "resume", release_raw, node, node_digest, uv_digest)
        else:
            installed = self.timed_stage("install_verify", self.install, "verify", release_raw, node, node_digest, uv_digest)
        # Activation is deliberately excluded: local service qualification
        # requires its own consented operation, not an automatic side effect.
        return "install=" + installed + "\n" + self.timed_stage("report", self.report,
            release_raw, node, node_digest, uv_digest
        )

    # ---- install (root) ----------------------------------------------------
    def install(self, mode, release_raw, node, node_digest, uv_digest):
        self.require_privileged()
        if mode not in ("fresh", "resume", "status", "verify"):
            raise OrchestrationError("Invalid installer mode", 64)
        release = self.resolve_release(release_raw)
        self.check_trusted_source()
        with self.global_lock() as (key, fd):
            self.require_state_dir()
            self.manifest_binding(release, node, node_digest, uv_digest)
            self.fault("before-installer")
            return self._run_installer(mode, release, node, node_digest, uv_digest, key, fd)

    def _run_installer(self, mode, release, node, node_digest, uv_digest, key, fd):
        if self.install_runner is not None:
            return self.install_runner(mode, str(release), node, node_digest, uv_digest, fd)
        script = self.base / "installer-resource-adapters.py"
        env = {**os.environ, key: str(fd)}
        result = subprocess.run(
            ["/usr/bin/python3", "-I", str(script), mode, str(release),
             node, node_digest, uv_digest],
            capture_output=True, text=True, env=env, pass_fds=(fd,),
        )
        if result.stdout:
            sys.stdout.write(result.stdout)
        if result.stderr:
            sys.stderr.write(result.stderr)
        if result.returncode != 0:
            raise OrchestrationError(
                f"Development installer failed with exit status {result.returncode}",
                result.returncode,
            )
        lines = result.stdout.strip().splitlines()
        return lines[-1] if lines else ""

    # ---- local qualification (root, explicit stage) -----------------------
    def qualification_transaction(self, binding, release, key, fd):
        module = self._load_path("cptr_local_qualification",
                                 "local-qualification-transaction.py")
        if self.systemctl_runner is not None:
            run = self.systemctl_runner
        else:
            def run(command):
                return subprocess.run(command, check=True, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True, timeout=60).stdout.strip()
        if self.custom_probe is not None:
            probe = self.custom_probe
        else:
            def probe():
                wait_for_mcp_readiness(self.base / "probe-mcp.py",
                                       self.config_dir / "mcp.env")
        if self.custom_verify_installed is not None:
            verify_installed = lambda: self.custom_verify_installed(release)
        else:
            def verify_installed():
                bundle = release / "bundle"
                env = {**os.environ, key: str(fd)}
                try:
                    subprocess.run(
                        ["/usr/bin/python3", "-I", str(self.base / "local-unit-transaction.py"),
                         "--verify", str(bundle)],
                        check=True, capture_output=True, text=True, env=env, pass_fds=(fd,), timeout=120,
                    )
                    subprocess.run(
                        ["/usr/bin/python3", "-I", str(self.base / "validate-resume-bundle.py"),
                         str(release), str(self.root / "var/lib/cptr/data/oneclick-bootstrap.env")],
                        check=True, capture_output=True, text=True, timeout=120,
                    )
                except subprocess.CalledProcessError as error:
                    raise module.QualificationError(
                        "Installed bundle verification failed: " + (error.stderr or "").strip(), 65
                    ) from error
        if self.custom_verify_config is not None:
            verify_config = self.custom_verify_config
        else:
            def verify_config():
                env_path = self.config_dir / "mcp.env"
                info = env_path.lstat()
                import grp
                try:
                    cptr_gid = grp.getgrnam("cptr").gr_gid
                except KeyError as error:
                    raise module.QualificationError("Missing cptr group", 65) from error
                if (stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode)
                        or info.st_uid != self.root_uid or info.st_gid != cptr_gid
                        or stat.S_IMODE(info.st_mode) != 0o640):
                    raise module.QualificationError(
                        "MCP environment must be root:cptr mode 0640", 65
                    )
        return module.QualificationTransaction(
            self.state_dir, self.config_dir, self.units_dir, binding,
            run=run, probe=probe, verify_installed=verify_installed,
            verify_config=verify_config, fault=self.fault,
        )

    def qualify(self, mode, release_raw, node, node_digest, uv_digest):
        self.require_privileged()
        if mode not in ("fresh", "resume", "status", "verify"):
            raise OrchestrationError("Invalid qualification mode", 64)
        release = self.resolve_release(release_raw)
        self.check_trusted_source()
        with self.global_lock() as (key, fd):
            self.require_state_dir()
            binding = self.manifest_binding(release, node, node_digest, uv_digest)
            tx = self.qualification_transaction(binding, release, key, fd)
            if mode in ("fresh", "resume", "verify"):
                phase = self.installer_phase(binding)
                if phase != "committed":
                    raise OrchestrationError("Installation is not committed", 66)
            try:
                if mode == "fresh" and tx.run_mode("status") == "none":
                    # Before any local service starts, re-run the offline
                    # installer verification. Do not repeat it during
                    # resume/verify: the online backend/MCP units intentionally
                    # make that offline quiescence-gated check inapplicable.
                    verified = self._run_installer(
                        "verify", release, node, node_digest, uv_digest, key, fd
                    )
                    if verified != "committed":
                        raise OrchestrationError("Installer verification did not commit", 66)
                return tx.run_mode(mode)
            except Exception as error:
                if isinstance(error, RuntimeError) and hasattr(error, "code"):
                    raise OrchestrationError(str(error), error.code) from error
                raise

    def report(self, release_raw, node, node_digest, uv_digest):
        self.require_privileged()
        release = self.resolve_release(release_raw)
        self.check_trusted_source()
        with self.global_lock() as (key, fd):
            self.require_state_dir()
            binding = self.manifest_binding(release, node, node_digest, uv_digest)
            install = self.installer_phase(binding)
            tx = self.qualification_transaction(binding, release, key, fd)
            qualification = tx.run_mode("status")
        # Local backend/MCP qualification is deliberately distinct from full
        # ChatGPT/tunnel/browser/plugin/production acceptance. Never label a
        # finished local module as full acceptance.
        lines = [
            f"install={install}",
            f"local_backend_mcp={qualification}",
            "qualification_scope=local_backend_mcp_only",
        ]
        lines.extend(f"{name}={note}" for name, note in COMPONENT_NOTES)
        return "\n".join(lines)


USAGE = """Usage:
  install.sh --development-orchestrate prepare-prebuilt RELEASE MANIFEST SIGNATURE
  install.sh --development-orchestrate publish-prebuilt STAGE RELEASE
  install.sh --development-orchestrate build RELEASE MANIFEST
  install.sh --development-orchestrate seal RELEASE [MANIFEST]
  install.sh --development-orchestrate install fresh|resume|status|verify RELEASE NODE NODE_SHA256 UV_SHA256
  install.sh --development-orchestrate qualify fresh|resume|status|verify RELEASE NODE NODE_SHA256 UV_SHA256
  install.sh --development-orchestrate report RELEASE NODE NODE_SHA256 UV_SHA256\n  install.sh --development-orchestrate development fresh|resume|status|verify RELEASE NODE NODE_SHA256 UV_SHA256
"""


def parse_args(argv):
    if not argv:
        raise OrchestrationError(USAGE.rstrip(), 64)
    command = argv[0]
    if command in ("prepare-prebuilt", "publish-prebuilt"):
        if len(argv) != (4 if command == "prepare-prebuilt" else 3):
            raise OrchestrationError(USAGE.rstrip(), 64)
        return command, argv[1:]
    if command == "build":
        if len(argv) != 3:
            raise OrchestrationError(USAGE.rstrip(), 64)
        return command, argv[1:]
    if command == "seal":
        if len(argv) not in (2, 3):
            raise OrchestrationError(USAGE.rstrip(), 64)
        return command, argv[1:]
    if command in ("install", "qualify", "development"):
        if len(argv) != 6 or argv[1] not in ("fresh", "resume", "status", "verify"):
            raise OrchestrationError(USAGE.rstrip(), 64)
        return command, argv[1:]
    if command == "report":
        if len(argv) != 5:
            raise OrchestrationError(USAGE.rstrip(), 64)
        return command, argv[1:]
    raise OrchestrationError(USAGE.rstrip(), 64)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    base = Path(__file__).resolve().parent
    try:
        command, args = parse_args(argv)
        if command == "build":
            if os.geteuid() == 0:
                raise OrchestrationError("Release build must not run as root", 77)
            orchestrator = DevelopmentOrchestrator(base, "/", 0, 0, privileged=False)
            result = orchestrator.build(*args)
        else:
            if os.geteuid() != 0:
                raise OrchestrationError("Privileged development orchestration requires root", 77)
            orchestrator = DevelopmentOrchestrator(base, "/", 0, 0, privileged=True)
            if command == "prepare-prebuilt":
                orchestrator.check_trusted_source()
                raw = orchestrator._read_bounded(Path(args[1]), 0, {0}, LIMIT)
                signature = orchestrator._read_bounded(Path(args[2]), 0, {0}, 16384)
                result = orchestrator.prepare_prebuilt(args[0], raw, signature)
            elif command == "publish-prebuilt":
                result = orchestrator.publish_prebuilt(*args)
            elif command == "seal":
                result = orchestrator.seal(*args)
            elif command == "install":
                result = orchestrator.install(args[0], *args[1:])
            elif command == "qualify":
                result = orchestrator.qualify(args[0], *args[1:])
            elif command == "development":
                result = orchestrator.development_entry(args[0], *args[1:])
            else:
                result = orchestrator.report(*args)
        if result:
            if command == "qualify":
                print(f"local_backend_mcp={result}")
            else:
                print(result)
        return 0
    except OrchestrationError as error:
        print(f"Development orchestration failed: {error}", file=sys.stderr)
        return error.code
    except BlockingIOError:
        print("Development orchestration failed: another operation is active", file=sys.stderr)
        return 75
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"Development orchestration failed: {error}", file=sys.stderr)
        return 65


if __name__ == "__main__":
    raise SystemExit(main())
