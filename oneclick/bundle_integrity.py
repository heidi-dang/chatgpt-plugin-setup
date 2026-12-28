"""Durable integrity record for an inactive local qualification bundle."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

FILES = ("backend.env", "mcp.env", "STATUS", "tunnel.zip", "tunnel-client",
         "units/cptr-backend.service", "units/cptr-mcp.service")
RECORD = "integrity.json"

def prebuilt_binding(release):
    """Authenticate the protected publication record for privileged consumers."""
    import runpy
    base = Path(__file__).resolve().parent
    orch = runpy.run_path(str(base / "development-orchestrator.py"))["DevelopmentOrchestrator"](base)
    orch.require_privileged()
    orch.check_trusted_source()
    orch.require_state_dir()
    pins = orch.read_manifest(base / "releases.env", require_root_owned=True)
    evidence = orch.state_dir / ("sealed-prebuilt-" + release.name)
    if not os.path.lexists(evidence):
        raise ValueError("Missing authenticated publication evidence")
    return orch.validate_sealed_release(release, pins)

def build_binding(release):
    evidence = Path("/var/lib/cptr-oneclick") / ("sealed-prebuilt-" + release.name)
    if os.path.lexists(evidence) or not (release / "build-complete").is_file():
        return "authenticated_prebuilt:" + prebuilt_binding(release)
    return hashlib.sha256((release / "build-complete").read_bytes()).hexdigest()

def snapshot(release, bundle, uid):
    entries = {}
    for path in (bundle, *bundle.rglob("*")):
        info = path.lstat()
        if info.st_uid != uid or info.st_mode & 0o022:
            raise ValueError(f"Unsafe bundle ownership or mode: {str(path.relative_to(bundle))!r}, uid={info.st_uid}, expected_uid={uid}, mode={stat.S_IMODE(info.st_mode):04o}")
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise ValueError("Unsafe bundle entry")
        if path == bundle or path == bundle / RECORD:
            continue
        name = path.relative_to(bundle).as_posix()
        if stat.S_ISDIR(info.st_mode):
            if name != "units":
                raise ValueError("Unexpected bundle directory")
            continue
        with path.open("rb") as stream:
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(1024*1024), b""):
                digest.update(block)
            os.fsync(stream.fileno())
        entries[name] = {"sha256": digest.hexdigest(), "mode": stat.S_IMODE(info.st_mode)}
    if set(entries) != set(FILES):
        raise ValueError("Incomplete or unexpected bundle contents")
    return {"version": 1, "release": str(release.resolve()),
            "build": build_binding(release),
            "files": entries}

def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def seal(release, bundle, uid=None):
    record = snapshot(release, bundle, os.getuid() if uid is None else uid)
    with (bundle/RECORD).open("x") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(record, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    sync_dir(bundle/"units")
    sync_dir(bundle)

def verify(release, bundle, uid=0):
    actual = snapshot(release, bundle, uid)
    record = bundle/RECORD
    if stat.S_IMODE(record.lstat().st_mode) != 0o600:
        raise ValueError("Unsafe integrity record")
    if json.loads(record.read_text()) != actual:
        raise ValueError("Bundle integrity mismatch")

if __name__ == "__main__":
    if sys.argv[1] == "seal":
        seal(Path(sys.argv[2]), Path(sys.argv[3]))
    elif sys.argv[1] == "validate-prebuilt":
        prebuilt_binding(Path(sys.argv[2]))
    elif sys.argv[1] == "sync":
        sync_dir(Path(sys.argv[2]))
    else:
        raise SystemExit(64)
