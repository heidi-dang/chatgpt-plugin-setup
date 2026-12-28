"""Strict signed artifact manifest parser; trust anchor supplied by caller."""
import hashlib
import json
import re
import subprocess
from urllib.parse import urlsplit

def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate manifest key")
        result[key] = value
    return result

def validate(raw, platform, pins):
    if len(raw) > 1048576:
        raise ValueError("Manifest too large")
    m = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(m, dict) or set(m) != {"version", "platform", "sources", "qualified", "artifacts"}:
        raise ValueError("Invalid manifest schema")
    if type(m["version"]) is not int or m["version"] != 1 or m["qualified"] is not True:
        raise ValueError("Unqualified manifest")
    if m["platform"] != platform or m["sources"] != pins:
        raise ValueError("Platform or source mismatch")
    if set(pins) != {"backend", "plugin", "extension"} or any(not isinstance(v, str) or not re.fullmatch("[0-9a-f]{40}", v) for v in pins.values()):
        raise ValueError("Invalid source pins")
    artifacts = m["artifacts"]
    if not isinstance(artifacts, list) or not 1 <= len(artifacts) <= 64:
        raise ValueError("Invalid artifact count")
    names = set()
    for a in artifacts:
        if not isinstance(a, dict) or set(a) != {"name", "sha256", "size", "url"}:
            raise ValueError("Invalid artifact schema")
        name = a["name"]
        if not isinstance(name, str) or not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name) or name in names:
            raise ValueError("Invalid or duplicate artifact name")
        names.add(name)
        if not isinstance(a["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", a["sha256"]):
            raise ValueError("Invalid digest")
        if type(a["size"]) is not int or not 0 < a["size"] <= 8 * 1024**3:
            raise ValueError("Invalid size")
        if not isinstance(a["url"], str):
            raise ValueError("Invalid URL")
        if any(ord(char) <= 0x20 or ord(char) == 0x7f for char in a["url"]) or "#" in a["url"]:
            raise ValueError("Invalid artifact URL")
        u = urlsplit(a["url"])
        if u.scheme != "https" or not u.hostname or u.username is not None or u.password is not None:
            raise ValueError("Invalid artifact URL")
        try:
            port = u.port
        except ValueError as exc:
            raise ValueError("Invalid artifact URL") from exc
        if port == 0:
            raise ValueError("Invalid artifact URL")
    if sum(a["size"] for a in artifacts) > 16 * 1024**3:
        raise ValueError("Aggregate artifact size exceeded")
    if not {"sbom.json", "qualification.json"} <= names:
        raise ValueError("Missing qualification evidence")
    return m

def authenticate(raw, signature, public_key, expected_key_sha256, platform, pins):
    """Verify exact bytes with an externally pinned PEM key; no implicit trust."""
    import os
    if len(raw) > 1048576 or len(signature) > 16384 or len(public_key) > 65536:
        raise ValueError("Signature input limit exceeded")
    if hashlib.sha256(public_key).hexdigest() != expected_key_sha256:
        raise ValueError("Untrusted key")
    # Sealed anonymous files avoid pathname substitution and temporary disk files.
    import fcntl
    descriptors = []
    try:
        for data in (raw, signature, public_key):
            fd = os.memfd_create("cptr-signature", os.MFD_ALLOW_SEALING)
            descriptors.append(fd)
            with os.fdopen(os.dup(fd), "wb") as stream:
                stream.write(data)
            os.lseek(fd, 0, os.SEEK_SET)
            fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
        message, sig, key = [f"/proc/self/fd/{fd}" for fd in descriptors]
        result = subprocess.run(["/usr/bin/openssl", "dgst", "-sha256", "-verify", key, "-signature", sig, message], pass_fds=tuple(descriptors), capture_output=True, timeout=10)
        if result.returncode:
            raise ValueError("Invalid manifest signature")
        return validate(raw, platform, pins)
    finally:
        for fd in descriptors:
            os.close(fd)


def host_platform():
    import platform
    import os
    release = platform.freedesktop_os_release()
    machine = {"x86_64":"amd64", "aarch64":"arm64"}.get(platform.machine())
    if release.get("ID") != "ubuntu" or release.get("VERSION_ID") not in ("22.04","24.04") or machine is None:
        raise ValueError("Unsupported host platform")
    return "ubuntu-" + release["VERSION_ID"] + "-" + machine
