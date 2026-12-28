#!/usr/bin/env python3
"""Fail-closed, existing-Ubuntu development pipeline dispatcher.

Uses the existing supervised unprivileged build, privileged seal and immutable
installer coordinator. No production qualification or service activation.
"""
import os
from pathlib import Path
import json
import fcntl
import uuid
import pwd
import re
import runpy
import stat
import subprocess
import sys

BASE = Path(__file__).resolve().parent
USAGE = "Usage: install.sh --development fresh|resume|status|verify RELEASE NODE NODE_SHA256 UV_SHA256"
MODES = ("fresh", "resume", "status", "verify")
STAGES = ("bootstrap-intent", "bootstrap-complete", "build-intent", "build-complete", "seal-intent", "seal-complete", "install-intent", "install-complete")


def validate_transition(previous, stage):
    if stage not in STAGES or (previous is None and stage != STAGES[0]):
        raise DispatchError("Invalid initial pipeline stage", 73)
    if previous is not None and (previous not in STAGES or STAGES.index(stage) - STAGES.index(previous) not in (0, 1)):
        raise DispatchError("Invalid pipeline stage transition", 73)


class DispatchError(RuntimeError):
    def __init__(self, message, code=65):
        super().__init__(message)
        self.code = code


def require_compatible_host():
    """Require supported Ubuntu; never require a disposable-host acknowledgement."""
    values = {}
    for line in Path("/etc/os-release").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            values[key] = value.strip('"')
    if values.get("ID") != "ubuntu" or values.get("VERSION_ID") not in ("22.04", "24.04"):
        raise DispatchError("Development bootstrap supports Ubuntu 22.04/24.04 only", 65)


def validate_args(argv):
    if len(argv) != 5 or argv[0] not in MODES:
        raise DispatchError(USAGE, 64)
    mode, release, node, node_sha, uv_sha = argv
    if not re.fullmatch(r"/opt/cptr/releases/[A-Za-z0-9_-]+", release):
        raise DispatchError("Invalid release path", 65)
    if not re.fullmatch(r"22\.[0-9]+\.[0-9]+", node):
        raise DispatchError("Invalid Node version", 65)
    if any(not re.fullmatch(r"[a-f0-9]{64}", v) for v in (node_sha, uv_sha)):
        raise DispatchError("Invalid pinned toolchain digests", 65)
    return mode, release, node, node_sha, uv_sha


def checked(command, *, pass_fds=(), env=None):
    result = subprocess.run(command, pass_fds=pass_fds, env=env, check=False)
    if result.returncode:
        raise DispatchError(f"Stage failed ({command[0]}, exit {result.returncode})",
                            result.returncode if result.returncode > 0 else 128 - result.returncode)


def build_account():
    """Build as the invoking non-root user, never as the service account."""
    raw = os.environ.get("SUDO_UID")
    if raw is None or not raw.isdecimal():
        raise DispatchError("Invoke from a non-root builder with sudo (SUDO_UID required)", 77)
    uid = int(raw)
    if uid == 0:
        raise DispatchError("Root is not a permitted build identity", 77)
    account = pwd.getpwuid(uid)
    if account.pw_name in ("root", "cptr") or account.pw_uid < 1000:
        raise DispatchError("Unsafe build account", 77)
    return account


def run_stage(*args, fd=None):
    env = dict(os.environ)
    passed = ()
    if fd is not None:
        key = "CPTR_INSTALLER_LOCK_FD"
        env[key] = str(fd)
        passed = (fd,)
    checked(["/usr/bin/python3", "-I", str(BASE / "development-orchestrator.py"), *args],
            pass_fds=passed, env=env)


def phase(release):
    """Classify release without modifying it or discarding partial work."""
    path = Path(release)
    status = Path(release + ".status.json")
    if not os.path.lexists(path) and not os.path.lexists(status):
        return "absent"
    if not os.path.lexists(path) or not os.path.lexists(status):
        return "partial"
    if path.is_symlink() or status.is_symlink() or not path.is_dir():
        raise DispatchError("Untrusted release staging resource", 65)
    owners = {path.lstat().st_uid, status.lstat().st_uid}
    if owners == {0}:
        return "sealed"
    if 0 not in owners and len(owners) == 1:
        return "built"
    raise DispatchError("Release ownership is inconsistent", 65)


def _valid_process_identity(value):
    return (isinstance(value, dict) and set(value) == {"pid", "start_ticks", "boot_id"}
            and type(value["pid"]) is int and value["pid"] > 1
            and type(value["start_ticks"]) is int and value["start_ticks"] >= 0
            and isinstance(value["boot_id"], str) and bool(value["boot_id"]))


def _boot_id():
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError as error:
        raise DispatchError("Cannot determine boot identity", 73) from error


def _proc_stat(pid):
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise DispatchError("Cannot inspect build process identity", 73) from error
    try:
        fields = raw.rsplit(")", 1)[1].split()
        return fields[0], int(fields[2]), int(fields[3]), int(fields[19])
    except (IndexError, ValueError) as error:
        raise DispatchError("Malformed build process identity", 73) from error


def _identity_alive(identity):
    try:
        current_boot = _boot_id()
    except DispatchError:
        raise
    if identity["boot_id"] != current_boot:
        return False
    entry = _proc_stat(identity["pid"])
    if entry is None:
        return False
    state, _pgrp, _session, start_ticks = entry
    if start_ticks != identity["start_ticks"]:
        return False
    return state not in ("Z", "X", "x")


def _session_or_group_alive(guardian):
    if guardian["boot_id"] != _boot_id():
        return False
    try:
        entries = list(Path("/proc").iterdir())
    except OSError as error:
        raise DispatchError("Cannot inspect build process group", 73) from error
    for entry in entries:
        if not entry.name.isdecimal():
            continue
        record = _proc_stat(int(entry.name))
        if record is None:
            continue
        state, pgrp, session, _start_ticks = record
        if state in ("Z", "X", "x"):
            continue
        if pgrp == guardian["pid"] or session == guardian["pid"]:
            return True
    return False


def _build_stopped(receipt):
    """Prove a recorded build process group cannot still be running."""
    state = receipt.get("state")
    if state == "starting":
        # Starting is recorded before the supervisor releases the guardian
        # (GO handshake), so a dead identified supervisor cannot have a worker.
        supervisor = receipt.get("supervisor")
        if not _valid_process_identity(supervisor):
            return False
        return not _identity_alive(supervisor)
    if state == "running":
        supervisor = receipt.get("supervisor")
        guardian = receipt.get("guardian")
        if not (_valid_process_identity(supervisor)
                and _valid_process_identity(guardian)):
            return False
        if _identity_alive(supervisor) or _identity_alive(guardian):
            return False
        return not _session_or_group_alive(guardian)
    return False


def _read_build_receipt(status, builder_uid, *, dir_fd=None):
    receipt_fd = os.open(status, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=dir_fd)
    try:
        info = os.fstat(receipt_fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != builder_uid
                or info.st_nlink != 1 or info.st_mode & 0o022 or info.st_size > 65536):
            raise DispatchError("Untrusted failed build receipt", 73)
        raw = os.read(receipt_fd, 65537)
    finally:
        os.close(receipt_fd)
    if len(raw) > 65536:
        raise DispatchError("Untrusted failed build receipt", 73)
    try:
        receipt = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DispatchError("Invalid build supervision receipt", 73) from error
    if not isinstance(receipt, dict):
        raise DispatchError("Invalid build supervision receipt", 73)
    return receipt


def _partial_archive_name(destination, destination_fd, release_name, status_name,
                          builder_uid):
    """Find at most one incomplete archive left by an interrupted attempt."""
    pattern = re.compile(r"^\.failed-" + re.escape(release_name) + r"-[0-9a-f]{32}$")
    candidates = []
    for entry_name in sorted(os.listdir(destination_fd)):
        if not pattern.match(entry_name):
            continue
        info = os.stat(entry_name, dir_fd=destination_fd, follow_symlinks=False)
        if (not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o700):
            raise DispatchError("Untrusted failed-build archive", 73)
        afd = os.open(entry_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                      dir_fd=destination_fd)
        try:
            opened = os.fstat(afd)
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                raise DispatchError("Failed-build archive changed", 73)
            names = set(os.listdir(afd))
            if status_name in names:
                continue
            if not names <= {release_name}:
                raise DispatchError("Ambiguous partial failed-build archive", 73)
            if release_name in names:
                child = os.stat(release_name, dir_fd=afd, follow_symlinks=False)
                if (not stat.S_ISDIR(child.st_mode)
                        or child.st_uid != builder_uid):
                    raise DispatchError("Untrusted partial failed-build output", 73)
            candidates.append(entry_name)
        finally:
            os.close(afd)
    if len(candidates) > 1:
        raise DispatchError("Ambiguous partial failed-build archives", 73)
    return candidates[0] if candidates else None


def preserve_failed_build(release, builder_uid, *, archive_parent=None, parent_fd=None):
    """Archive only a terminal failed attempt, never an active or unknown build.

    The parent lock excludes the existing build orchestrator. A private archive
    preserves both output and receipt; ambiguous interruptions fail closed.
    """
    path = Path(release)
    status = Path(str(path) + ".status.json")
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW) if parent_fd is None else os.dup(parent_fd)
    try:
        actual, named = os.fstat(fd), path.parent.lstat()
        if not stat.S_ISDIR(actual.st_mode) or (actual.st_dev, actual.st_ino) != (named.st_dev, named.st_ino):
            raise DispatchError("Invalid archive parent descriptor", 73)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.fstat(fd).st_uid != builder_uid:
            raise DispatchError("Unexpected build parent owner", 73)
        receipt = _read_build_receipt(status.name, builder_uid, dir_fd=fd)
        state = receipt.get("state")
        exit_code = receipt.get("exit_code")
        if state in ("finished", "cleanup_failed"):
            if type(exit_code) is not int or exit_code == 0:
                raise DispatchError("Build termination not established; preserve for review", 73)
        elif state in ("running", "starting"):
            if not _build_stopped(receipt):
                raise DispatchError("Build termination not established; preserve for review", 73)
        else:
            raise DispatchError("Build termination not established; preserve for review", 73)
        if os.path.lexists(path):
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != builder_uid:
                raise DispatchError("Untrusted failed build output", 73)
        destination = Path(archive_parent) if archive_parent is not None else path.parent
        destination_fd = os.open(destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(destination_fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o022:
                raise DispatchError("Untrusted archive parent", 73)
            archive_name = _partial_archive_name(
                destination, destination_fd, path.name, status.name, builder_uid)
            if archive_name is None:
                archive_name = ".failed-" + path.name + "-" + uuid.uuid4().hex
                os.mkdir(archive_name, mode=0o700, dir_fd=destination_fd)
                os.fsync(destination_fd)
            archive_fd = os.open(archive_name,
                                 os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                 dir_fd=destination_fd)
        finally:
            os.close(destination_fd)
        archive = destination / archive_name
        # Move output first: if interrupted, the terminal receipt remains
        # available for a subsequent recovery attempt. A retry reuses the same
        # incomplete archive so evidence is never split across attempts.
        try:
            present = set(os.listdir(archive_fd))
            if os.path.lexists(path):
                if path.name in present:
                    raise DispatchError("Duplicate failed build output in archive", 73)
                os.rename(path.name, path.name, src_dir_fd=fd, dst_dir_fd=archive_fd)
                os.fsync(archive_fd)
                os.fsync(fd)
            if status.name in present:
                raise DispatchError("Failed build receipt already archived", 73)
            os.rename(status.name, status.name, src_dir_fd=fd, dst_dir_fd=archive_fd)
            os.fsync(archive_fd)
        finally:
            os.close(archive_fd)
        os.fsync(fd)
        return archive
    finally:
        os.close(fd)


def repair_private_runtime_modes(controller, release, builder, env):
    """Resume a successful private-build receipt rejected on UV mode bits only.

    Caller holds the global and release-parent locks and has verified marker,
    supervision receipt and immutable artifact identity. Repair runs as the
    original builder; the strict seal scan and subsequent seal remain mandatory.
    """
    try:
        controller.scan_release_for_seal(release, 0)
    except RuntimeError as error:
        if str(error) != "Writable release resource":
            raise
    else:
        return
    checked(["/usr/sbin/runuser", "-u", builder.pw_name, "--",
             "/usr/bin/python3", "-I", str(BASE / "normalize-build-runtime-modes.py"),
             str(release)], env={k: v for k, v in env.items()
                                 if k not in ("CPTR_INSTALLER_LOCK_FD", "CPTR_BUILD_PARENT_FD")})
    controller.scan_release_for_seal(release, 0)


def complete_pending_marker(release, builder_uid, pins, builder_name, *,
                            runner=None, base=None):
    """Finish marker publication for a supervised successful build after a crash.

    Returns False when the state is not an unpublished successful build so the
    caller can apply normal failed-build archival or verification. Raises on
    untrusted or ambiguous evidence.
    """
    path = Path(release)
    status = Path(str(path) + ".status.json")
    try:
        receipt = _read_build_receipt(status, builder_uid)
    except (FileNotFoundError, DispatchError):
        return False
    if receipt.get("state") != "finished" or receipt.get("exit_code") != 0:
        return False
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != builder_uid or info.st_mode & 0o022):
        raise DispatchError("Untrusted successful build output", 73)
    marker = path / "build-complete"
    if os.path.lexists(marker):
        return False
    parent_info = path.parent.lstat()
    if (stat.S_ISLNK(parent_info.st_mode) or not stat.S_ISDIR(parent_info.st_mode)
            or parent_info.st_uid != builder_uid or parent_info.st_mode & 0o022):
        raise DispatchError("Release parent is not delegated to build account", 73)
    directory_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        pending_fd = os.open("build-complete.pending",
                             os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=directory_fd)
        try:
            pending_info = os.fstat(pending_fd)
            if (not stat.S_ISREG(pending_info.st_mode)
                    or pending_info.st_uid != builder_uid
                    or pending_info.st_nlink != 1
                    or stat.S_IMODE(pending_info.st_mode) != 0o600
                    or pending_info.st_size > 4096):
                raise DispatchError("Untrusted pending build marker", 73)
            raw = os.read(pending_fd, 4097)
        finally:
            os.close(pending_fd)
    finally:
        os.close(directory_fd)
    if len(raw) > 4096:
        raise DispatchError("Untrusted pending build marker", 73)
    try:
        tokens = raw.decode("utf-8").split()
    except UnicodeDecodeError as error:
        raise DispatchError("Invalid pending build marker", 73) from error
    expected = [pins[key] for key in ("BACKEND_SHA", "PLUGIN_SHA", "EXTENSION_SHA")]
    if tokens != expected:
        raise DispatchError("Pending build marker tuple mismatch", 73)
    command = ["/usr/sbin/runuser", "-u", builder_name, "--",
               "/usr/bin/python3", "-I",
               str((BASE if base is None else Path(base)) / "publish-build.py"),
               str(path)]
    if runner is None:
        env = {key: value for key, value in os.environ.items()
               if key != "CPTR_INSTALLER_LOCK_FD"}
        checked(command, env=env)
    else:
        runner(command)
    return True


def save_progress(release, stage, node, node_sha, uv_sha, *, root=Path("/"), root_uid=0, binding=None, artifact_digest=None):
    """Atomic, durable intent for bootstrap, build, seal and installation."""
    journal = root / "var/lib/.cptr-development-pipeline.json"
    parent = journal.parent
    info = parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != root_uid
            or info.st_mode & 0o022):
        raise DispatchError("Untrusted pipeline journal parent", 65)
    doc = {"version": 1, "release": release, "stage": stage, "node": node,
           "node_digest": node_sha, "uv_digest": uv_sha}
    if binding is not None:
        doc["binding"] = binding
    if artifact_digest is not None:
        if not re.fullmatch(r"[a-f0-9]{64}", artifact_digest):
            raise DispatchError("Invalid artifact digest", 65)
        doc["artifact_digest"] = artifact_digest
    previous = None
    if os.path.lexists(journal):
        fd = os.open(journal, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != root_uid
                    or stat.S_IMODE(st.st_mode) != 0o600 or st.st_nlink != 1
                    or st.st_size > 65536):
                raise DispatchError("Untrusted pipeline journal", 65)
            old = json.loads(os.read(fd, 65537))
        finally:
            os.close(fd)
        if (not isinstance(old, dict) or old.get("version") != 1
                or {k: old.get(k) for k in
                    ("release", "node", "node_digest", "uv_digest")} !=
                {k: doc[k] for k in
                    ("release", "node", "node_digest", "uv_digest")}):
            raise DispatchError("Pipeline journal immutable binding mismatch", 73)
        if old.get("binding") != doc.get("binding"):
            raise DispatchError("Pipeline builder or release tuple changed", 73)
        if old.get("artifact_digest") is not None and old["artifact_digest"] != artifact_digest:
            raise DispatchError("Pipeline artifact digest changed", 73)
        previous = old.get("stage")
    validate_transition(previous, stage)
    temporary = parent / (".cptr-pipeline-" + uuid.uuid4().hex)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        data = json.dumps(doc, sort_keys=True).encode()
        while data:
            written = os.write(fd, data)
            if written <= 0:
                raise DispatchError("Pipeline journal short write", 65)
            data = data[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(temporary, journal)
    directory_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def pipeline_status(release, node, node_sha, uv_sha, *, root=Path("/"), root_uid=0):
    """Report a trusted in-progress build without requiring root-owned sealing.

    Return None for absent or install-complete pipeline journals, for which
    the existing installed-state reporter remains authoritative. Never turn a
    legacy running receipt into a terminal claim.
    """
    journal = root / "var/lib/.cptr-development-pipeline.json"
    parent = journal.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != root_uid or parent.st_mode & 0o022:
        raise DispatchError("Untrusted pipeline journal parent", 65)
    try:
        fd = os.open(journal, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != root_uid
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_size > 65536):
            raise DispatchError("Untrusted pipeline journal", 65)
        try:
            saved = json.loads(os.read(fd, 65537))
        except (ValueError, UnicodeDecodeError) as exc:
            raise DispatchError("Invalid pipeline journal", 65) from exc
    finally:
        os.close(fd)
    expected = {"release": release, "node": node, "node_digest": node_sha, "uv_digest": uv_sha}
    if (not isinstance(saved, dict) or saved.get("version") != 1
            or any(saved.get(k) != v for k, v in expected.items())
            or saved.get("stage") not in STAGES):
        raise DispatchError("Pipeline journal immutable binding mismatch", 73)
    stage = saved["stage"]
    if stage == "install-complete":
        return None
    result = {"pipeline_stage": stage, "installation": "not_committed",
              "release_qualified": False, "build_receipt": "not_verified"}
    if stage in ("build-intent", "build-complete"):
        binding = saved.get("binding")
        uid = binding.get("uid") if isinstance(binding, dict) else None
        if type(uid) is int and uid > 0:
            status = root / (release.lstrip("/") + ".status.json")
            try:
                receipt = _read_build_receipt(status, uid)
            except FileNotFoundError:
                receipt = None
            if receipt:
                state = receipt.get("state")
                if state in ("starting", "running"):
                    result["build_receipt"] = "stopped_verified" if _build_stopped(receipt) else "termination_unverified"
                elif state in ("finished", "cleanup_failed") and type(receipt.get("exit_code")) is int:
                    result["build_receipt"] = state
                    result["build_exit_code"] = receipt["exit_code"]
    return result


def main(argv):
    mode, release, node, node_sha, uv_sha = validate_args(argv)
    if os.geteuid() != 0:
        raise DispatchError("Development pipeline requires a privileged controller", 77)
    if mode == "status":
        snapshot = pipeline_status(release, node, node_sha, uv_sha)
        if snapshot is not None:
            print(json.dumps(snapshot, sort_keys=True))
            return
    if mode in ("status", "verify"):
        run_stage("development", mode, release, node, node_sha, uv_sha)
        return
    require_compatible_host()
    original = build_account()
    lock_module = runpy.run_path(str(BASE / "global-installer-lock.py"))
    with lock_module["locked"]() as fd:
        env = dict(os.environ)
        env[lock_module["KEY"]] = str(fd)
        env.pop("CPTR_INSTALLER_ENTRY_PID", None)
        # Read-only checks of immutable release identity before any host change.
        orchestrator = runpy.run_path(str(BASE / "development-orchestrator.py"))
        controller = orchestrator["DevelopmentOrchestrator"](BASE)
        controller.check_trusted_source()
        controller.resolve_release(release)
        pins = controller.read_manifest(BASE / "releases.env")
        binding = {"uid": original.pw_uid, "gid": original.pw_gid,
                   "name": original.pw_name, "tuple": controller._tuple_from_pins(pins)}
        if pins.get("LOCAL_SOURCE_BUNDLES") == "true":
            helper = runpy.run_path(str(BASE / "local-source-bundle.py"))
            binding["source_bundles"] = helper["bundle_binding"](pins)
        artifact_digest = None
        def record(stage):
            save_progress(release, stage, node, node_sha, uv_sha, binding=binding,
                          artifact_digest=artifact_digest)
        # Do not trust a pre-existing pipeline journal with another target.
        # Validate immutable identity before allowing bootstrap or owner change.
        journal = Path("/var/lib/.cptr-development-pipeline.json")
        saved = None
        if os.path.lexists(journal):
            saved_fd = os.open(journal, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                saved_stat = os.fstat(saved_fd)
                if (not stat.S_ISREG(saved_stat.st_mode) or saved_stat.st_uid != 0
                        or saved_stat.st_nlink != 1
                        or stat.S_IMODE(saved_stat.st_mode) != 0o600
                        or saved_stat.st_size > 65536):
                    raise DispatchError("Untrusted pipeline journal", 65)
                saved = json.loads(os.read(saved_fd, 65537))
            finally:
                os.close(saved_fd)
            expected = {"release": release, "node": node, "node_digest": node_sha,
                        "uv_digest": uv_sha}
            if (not isinstance(saved, dict) or saved.get("version") != 1
                    or any(saved.get(key) != value for key, value in expected.items())):
                raise DispatchError("Pipeline journal immutable binding mismatch", 73)
        if saved is not None and saved.get("stage") not in ("bootstrap-intent", "bootstrap-complete", "build-intent", "build-complete", "seal-intent", "seal-complete", "install-intent", "install-complete"):
            raise DispatchError("Invalid pipeline journal stage", 65)
        if saved is not None and saved.get("binding") != binding:
            raise DispatchError("Pipeline builder or release tuple changed", 73)
        current = phase(release) if saved is None or saved.get("stage") not in ("seal-intent", "seal-complete", "install-intent", "install-complete") else "recovering"
        # A fresh release cannot be created against an existing, journaled
        # installation, even if the new release path is absent.
        if mode == "fresh":
            installer_journal = Path("/var/lib/cptr-oneclick/installer.json")
            if os.path.lexists(installer_journal):
                raise DispatchError("Installer journal exists: resume original release", 73)
        if mode == "fresh" and current != "absent":
            raise DispatchError("Release exists: use explicit resume", 73)
        stage = saved["stage"] if saved else None
        if mode == "resume" and stage is None:
            raise DispatchError("No pipeline intent", 66)
        if mode == "fresh" and stage is not None:
            raise DispatchError("Pipeline already journaled: use resume", 73)
        if stage is None:
            record("bootstrap-intent")
            stage = "bootstrap-intent"
        if stage == "bootstrap-intent":
            if current != "absent":
                raise DispatchError("Unexpected release during bootstrap", 73)
            checked(["/usr/bin/python3", "-I", str(BASE / "global-installer-lock.py"),
                     "entry", str(BASE / "bootstrap-development.sh"),
                     node, node_sha, uv_sha], pass_fds=(fd,), env=env)
            record("bootstrap-complete")
            stage = "bootstrap-complete"
        if stage in ("bootstrap-complete", "build-intent"):
            releases = Path(release).parent
            controller.check_release_parents(Path(release), releases.lstat().st_uid)
            directory_fd = os.open(releases, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(directory_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                info = os.fstat(directory_fd)
                if info.st_uid not in (0, original.pw_uid) or stat.S_IMODE(info.st_mode) != 0o755:
                    raise DispatchError("Untrusted release parent", 73)
                current = phase(release)
                if stage == "bootstrap-complete":
                    if current != "absent":
                        raise DispatchError("Unexpected build before intent", 73)
                    record("build-intent")
                if current in ("partial", "built") and mode == "resume":
                    try:
                        controller.verify_marker_and_status(Path(release), pins, {original.pw_uid})
                    except (RuntimeError, FileNotFoundError):
                        if not complete_pending_marker(
                                release, original.pw_uid, pins, original.pw_name,
                                runner=None, base=BASE):
                            preserve_failed_build(release, original.pw_uid,
                                                  archive_parent=releases.parent,
                                                  parent_fd=directory_fd)
                            current = "absent"
                        else:
                            controller.verify_marker_and_status(
                                Path(release), pins, {original.pw_uid})
                if current in ("partial", "built") and mode == "resume":
                    controller.verify_marker_and_status(Path(release), pins, {original.pw_uid})
                    controller.verify_built_artifacts(Path(release))
                    repair_private_runtime_modes(controller, Path(release), original, env)
                if current == "absent":
                    os.fchown(directory_fd, original.pw_uid, original.pw_gid)
                    os.fsync(directory_fd)
                    checked(["/usr/sbin/runuser", "-u", original.pw_name, "--",
                             "/usr/bin/env", "CPTR_BUILD_PARENT_FD=" + str(directory_fd),
                             # Use the verified, pinned toolchain. Never fall
                             # through to an unrelated host Node/npm or uv.
                             "PATH=/opt/cptr-toolchain/bin:/usr/local/bin:/usr/bin:/bin",
                             "/usr/bin/python3", "-I", str(BASE / "development-orchestrator.py"),
                             "build", release, str(BASE / "releases.env")],
                            pass_fds=(directory_fd,), env={k: v for k, v in env.items()
                                                           if k != lock_module["KEY"]})
            finally:
                os.close(directory_fd)
            # Existing output is never overwritten. Only a verified successful
            # receipt can advance an interrupted build.
            controller.verify_marker_and_status(Path(release), pins, {original.pw_uid})
            controller.verify_built_artifacts(Path(release))
            record("build-complete")
            stage = "build-complete"
        if stage in ("build-complete", "seal-intent"):
            if stage == "build-complete":
                record("seal-intent")
            entries, owner = controller.scan_release_for_seal(Path(release), 0)
            if owner not in (None, original.pw_uid):
                raise DispatchError("Foreign release builder", 73)
            run_stage("seal", release, fd=fd)
            artifact_digest = controller.validate_sealed_release(Path(release), pins)
            record("seal-complete")
            stage = "seal-complete"
        actual_digest = controller.validate_sealed_release(Path(release), pins)
        if artifact_digest is None:
            artifact_digest = saved.get("artifact_digest") if saved else None
        if artifact_digest != actual_digest:
            raise DispatchError("Missing or changed sealed artifact binding; manual review required", 73)
        if stage == "install-complete":
            run_stage("development", "verify", release, node, node_sha, uv_sha, fd=fd)
            return
        if stage == "seal-complete":
            record("install-intent")
        install_mode = "resume" if os.path.lexists(Path("/var/lib/cptr-oneclick/installer.json")) else "fresh"
        run_stage("development", install_mode, release, node, node_sha, uv_sha, fd=fd)
        record("install-complete")



if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except DispatchError as error:
        print("Development dispatch failed: " + str(error), file=sys.stderr)
        raise SystemExit(error.code)
    except BlockingIOError:
        print("Development dispatch refused: concurrent installer", file=sys.stderr)
        raise SystemExit(75)
    except (OSError, ValueError, RuntimeError) as error:
        print("Development dispatch failed: " + str(error), file=sys.stderr)
        raise SystemExit(65)
