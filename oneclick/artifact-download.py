"""Bounded HTTPS acquisition for independently authenticated manifests."""
import concurrent.futures
import importlib.util
import os
import hashlib
import json
from pathlib import Path
import ssl
import time
import urllib.request
from urllib.parse import urlsplit

spec = importlib.util.spec_from_file_location("artifact_cache", Path(__file__).with_name("artifact-cache.py"))
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Artifact redirects forbidden")

spec = importlib.util.spec_from_file_location("artifact_resume", Path(__file__).with_name("artifact-resume.py"))
resume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resume)

def acquire_all(directory, manifest, workers=4, timeout=120, opener=None):
    """Caller must authenticate manifest before invocation. No activation occurs."""
    if type(workers) is not int or not 1 <= workers <= 8 or not 0 < timeout <= 3600:
        raise ValueError("Invalid transfer limits")
    if opener is None:
        opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    def acquire(a):
        start = time.monotonic()
        try:
            fd, hit = cache.acquire(directory,None,a["sha256"],a["size"])
            received = 0
        except FileNotFoundError:
            fd, hit, received = resume.resume(directory,a,opener,cache,timeout,metrics=True)
        os.close(fd)
        return {"name":a["name"],"cache_hit":hit,"bytes_received":received,"elapsed_seconds":time.monotonic()-start}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(acquire,manifest["artifacts"]))

def acquire_authenticated(directory, raw, signature, public_key, key_digest, pins, **options):
    """Authenticate before any network or cache operation; no release activation."""
    spec = importlib.util.spec_from_file_location("artifact_manifest", Path(__file__).with_name("artifact-manifest.py"))
    manifest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(manifest)
    verified = manifest.authenticate(raw, signature, public_key, key_digest, manifest.host_platform(), pins)
    metrics = acquire_all(directory, verified, **options)
    return {"manifest_sha256": hashlib.sha256(raw).hexdigest(), "platform": verified["platform"], "transfers": metrics}


def prepare_authenticated(directory, destination, raw, signature, public_key, key_digest, pins, *, max_bytes, **options):
    """Prepare a private candidate, not a sealed or activated release."""
    spec = importlib.util.spec_from_file_location("artifact_manifest", Path(__file__).with_name("artifact-manifest.py"))
    manifest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(manifest)
    verified = manifest.authenticate(raw, signature, public_key, key_digest, manifest.host_platform(), pins)
    artifacts = {a["name"]: a for a in verified["artifacts"]}
    if set(artifacts) != {"release.tar.gz", "sbom.json", "qualification.json"}:
        raise ValueError("Unexpected preparation artifact set")
    # Disk snapshots are permitted only inside a root-controlled private tree.
    disk_parent = Path(destination).absolute().parent
    disk_backed = os.geteuid() == 0
    if disk_backed:
        for ancestor in (disk_parent, *disk_parent.parents):
            info = ancestor.lstat()
            import stat
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                disk_backed = False
                break
        if disk_backed and disk_parent.stat().st_mode & 0o077:
            disk_backed = False
    if not disk_backed and artifacts["release.tar.gz"]["size"] > 256*1024*1024:
        raise ValueError("Archive exceeds memory staging limit; disk-backed staging required")
    metrics = acquire_all(directory, verified, **options)
    def snapshot(name):
        import fcntl
        a = artifacts[name]
        fd, _ = cache.acquire(directory, None, a["sha256"], a["size"])
        if disk_backed:
            import tempfile
            sealed, snapshot_path = tempfile.mkstemp(prefix=".verified-artifact-", dir=disk_parent)
            # Once open, only this fd may access the verified snapshot.
            # Do not leave large residual copies after success or interruption.
            os.unlink(snapshot_path)
        else:
            sealed = os.memfd_create("cptr-artifact", os.MFD_ALLOW_SEALING)
        try:
            with os.fdopen(fd,"rb") as src, os.fdopen(os.dup(sealed),"wb") as dst:
                remaining = a["size"]
                while remaining:
                    block = src.read(min(remaining,1024*1024))
                    if not block:
                        raise ValueError("Truncated snapshot")
                    dst.write(block)
                    remaining -= len(block)
            if disk_backed:
                os.fchmod(sealed,0o400)
                os.fsync(sealed)
            else:
                fcntl.fcntl(sealed,fcntl.F_ADD_SEALS,fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL)
            with os.fdopen(os.dup(sealed),"rb") as stream:
                stream.seek(0)
                cache.verify(stream,a["sha256"],a["size"])
            os.lseek(sealed,0,os.SEEK_SET)
            return os.fdopen(sealed,"rb")
        except BaseException:
            os.close(sealed)
            raise
    for name in ("sbom.json","qualification.json"):
        if artifacts[name]["size"] > 4*1024*1024:
            raise ValueError("Evidence too large")
    with snapshot("qualification.json") as stream:
        receipt = json.load(stream,object_pairs_hook=manifest.unique)
    if receipt != {"qualified":True,"sources":pins,"platform":verified["platform"],"release_sha256":artifacts["release.tar.gz"]["sha256"]}:
        raise ValueError("Qualification evidence mismatch")
    with snapshot("sbom.json") as stream:
        sbom = json.load(stream,object_pairs_hook=manifest.unique)
    if not isinstance(sbom,dict) or sbom.get("bomFormat") != "CycloneDX" or not isinstance(sbom.get("components"),list) or not sbom["components"]:
        raise ValueError("Invalid SBOM")
    spec = importlib.util.spec_from_file_location("artifact_archive",Path(__file__).with_name("artifact-archive.py"))
    archive = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(archive)
    with snapshot("release.tar.gz") as stream:
        expanded = archive.extract(stream,destination,max_bytes)
    return {"manifest_sha256":hashlib.sha256(raw).hexdigest(),"expanded_bytes":expanded,"transfers":metrics,"state":"prepared_unsealed"}
