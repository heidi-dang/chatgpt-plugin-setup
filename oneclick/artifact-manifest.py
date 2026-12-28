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

def der_value(data, offset, tag):
    """Read one definite-length, minimally encoded DER element."""
    if offset + 2 > len(data) or data[offset] != tag:
        raise ValueError("Invalid manifest signature encoding")
    length = data[offset + 1]
    start = offset + 2
    if length & 0x80:
        width = length & 0x7f
        if not 1 <= width <= 4 or start + width > len(data) or data[start] == 0:
            raise ValueError("Invalid manifest signature encoding")
        length = int.from_bytes(data[start:start + width], "big")
        start += width
        if length < 128:
            raise ValueError("Invalid manifest signature encoding")
    end = start + length
    if end > len(data):
        raise ValueError("Invalid manifest signature encoding")
    return data[start:end], end


def positive_der_integer(data, offset):
    value, end = der_value(data, offset, 0x02)
    if (not value or value[0] & 0x80
            or (len(value) > 1 and value[0] == 0 and not value[1] & 0x80)
            or not any(value)):
        raise ValueError("Invalid manifest signature encoding")
    return value.lstrip(b"\0"), end


def validate_signature_encoding(signature, public_der):
    """Require the entire signature, not just a prefix accepted by OpenSSL."""
    spki, end = der_value(public_der, 0, 0x30)
    if end != len(public_der):
        raise ValueError("Invalid manifest signature encoding")
    algorithm, pos = der_value(spki, 0, 0x30)
    oid, _ = der_value(algorithm, 0, 0x06)
    key_bits, end = der_value(spki, pos, 0x03)
    if end != len(spki) or not key_bits or key_bits[0] != 0:
        raise ValueError("Invalid manifest signature encoding")
    if oid in (bytes.fromhex("2a8648ce3d0201"), bytes.fromhex("2a8648ce380401")):
        # ECDSA/DSA signatures are exactly a SEQUENCE of two positive integers.
        pair, end = der_value(signature, 0, 0x30)
        _, pos = positive_der_integer(pair, 0)
        _, pair_end = positive_der_integer(pair, pos)
        if end != len(signature) or pair_end != len(pair):
            raise ValueError("Invalid manifest signature encoding")
    elif oid in (bytes.fromhex("2a864886f70d010101"), bytes.fromhex("2a864886f70d01010a")):
        # RSA and RSA-PSS signatures have exactly the modulus width.
        key, end = der_value(key_bits[1:], 0, 0x30)
        modulus, pos = positive_der_integer(key, 0)
        _, key_end = positive_der_integer(key, pos)
        if end != len(key_bits) - 1 or key_end != len(key) or len(signature) != len(modulus):
            raise ValueError("Invalid manifest signature encoding")
    else:
        raise ValueError("Invalid manifest signature key algorithm")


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
        public_der = subprocess.run(
            ["/usr/bin/openssl", "pkey", "-pubin", "-in", key, "-outform", "DER"],
            pass_fds=(descriptors[2],), capture_output=True, timeout=10,
        )
        if public_der.returncode or not public_der.stdout or len(public_der.stdout) > 65536:
            raise ValueError("Invalid manifest signature key")
        validate_signature_encoding(signature, public_der.stdout)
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
