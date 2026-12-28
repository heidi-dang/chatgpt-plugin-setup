import importlib.util
import json
from pathlib import Path
import unittest
spec = importlib.util.spec_from_file_location("manifest", Path(__file__).resolve().parents[1]/"oneclick/artifact-manifest.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
class ManifestTests(unittest.TestCase):
    def test_schema(self):
        pins = dict.fromkeys(("backend","plugin","extension"), "a"*40)
        data = {"version":1,"platform":"ubuntu-24.04-amd64","sources":pins,"qualified":True,"artifacts":[{"name":n,"sha256":"b"*64,"size":1,"url":"https://example.invalid/"+n} for n in ("sbom.json","qualification.json")]}
        raw = json.dumps(data).encode()
        self.assertEqual(m.validate(raw,data["platform"],pins),data)
        with self.assertRaises(ValueError): m.validate(raw,"other",pins)
        with self.assertRaises(ValueError): m.authenticate(raw,b"invalid",b"key","0"*64,data["platform"],pins)
        with self.assertRaises(ValueError): m.validate(b'{"version":1,"version":1}',data["platform"],pins)
        data["artifacts"].append(data["artifacts"][0])
        with self.assertRaises(ValueError): m.validate(json.dumps(data).encode(),data["platform"],pins)
        data["artifacts"].pop()
        data["qualified"]=False
        with self.assertRaises(ValueError): m.validate(json.dumps(data).encode(),data["platform"],pins)

    def test_invalid_url_cannot_be_authenticated_even_if_artifact_cached(self):
        pins = dict.fromkeys(("backend", "plugin", "extension"), "a" * 40)
        platform = "ubuntu-24.04-amd64"
        for url in ("https://example.invalid/#", "https://@example.invalid/a",
                    "https://example.invalid:0/a", "https://example.invalid:99999/a",
                    "https://example.invalid/a\n", " https://example.invalid/a"):
            with self.subTest(url=url):
                data = dict(version=1, platform=platform, sources=pins, qualified=True,
                            artifacts=[dict(name=n, url=url, size=1, sha256="b"*64)
                                       for n in ("sbom.json","qualification.json")])
                with self.assertRaisesRegex(ValueError, "Invalid artifact URL"):
                    m.validate(json.dumps(data).encode(), platform, pins)

    def test_real_signature_and_tampering(self):
        import subprocess
        import hashlib
        def openssl(*args, data=None):
            return subprocess.run(["/usr/bin/openssl", *args], input=data, capture_output=True, check=True).stdout
        # Ephemeral test-only key, never persisted or trusted by installer.
        key = openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256")
        import os
        fd = os.memfd_create("fixture-key")
        try:
            os.write(fd,key)
            os.lseek(fd,0,0)
            def with_key(*args, data=None):
                os.lseek(fd,0,0)
                return subprocess.run(["/usr/bin/openssl", *args], input=data, capture_output=True, check=True, pass_fds=(fd,)).stdout
            path = f"/proc/self/fd/{fd}"
            pub = with_key("pkey","-in",path,"-pubout")
            pins = dict.fromkeys(("backend","plugin","extension"), "a"*40)
            platform = "ubuntu-24.04-amd64"
            raw = json.dumps({"version":1,"platform":platform,"sources":pins,"qualified":True,"artifacts":[{"name":n,"sha256":"b"*64,"size":1,"url":"https://example.invalid/"+n} for n in ("sbom.json","qualification.json")]}).encode()
            sig = with_key("dgst","-sha256","-sign",path,data=raw)
            digest = hashlib.sha256(pub).hexdigest()
            self.assertEqual(m.authenticate(raw,sig,pub,digest,platform,pins)["platform"],platform)
            with self.assertRaisesRegex(ValueError,"Invalid manifest signature"):
                m.authenticate(raw+b" ",sig,pub,digest,platform,pins)
            # Some OpenSSL ECDSA implementations verify a valid DER prefix
            # while ignoring trailing bytes depending on the encoded length.
            # Exercise enough independent real signatures to catch this.
            for _ in range(32):
                signed = with_key("dgst", "-sha256", "-sign", path, data=raw)
                with self.assertRaisesRegex(ValueError, "Invalid manifest signature"):
                    m.authenticate(raw, signed + b"forged", pub, digest, platform, pins)
        finally:
            os.close(fd)

    def test_rsa_manifest_signature_exact_width(self):
        import hashlib
        import os
        import subprocess
        cmd = ["/usr/bin/openssl"]
        key = subprocess.run(cmd + ["genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
                             capture_output=True, check=True).stdout
        fd = os.memfd_create("fixture-rsa-key")
        try:
            os.write(fd, key)
            path = f"/proc/self/fd/{fd}"
            pub = subprocess.run(cmd + ["pkey", "-in", path, "-pubout"],
                                 pass_fds=(fd,), capture_output=True, check=True).stdout
            pins = dict.fromkeys(("backend", "plugin", "extension"), "a"*40)
            platform = "ubuntu-24.04-amd64"
            raw = json.dumps(dict(version=1, platform=platform, sources=pins, qualified=True,
                                  artifacts=[dict(name=n, sha256="b"*64, size=1, url="https://example.invalid/"+n)
                                             for n in ("sbom.json", "qualification.json")])).encode()
            sig = subprocess.run(cmd + ["dgst", "-sha256", "-sign", path], input=raw,
                                 pass_fds=(fd,), capture_output=True, check=True).stdout
            digest = hashlib.sha256(pub).hexdigest()
            self.assertEqual(m.authenticate(raw, sig, pub, digest, platform, pins)["platform"], platform)
            for invalid in (sig + b"extra", sig[:-1]):
                with self.assertRaisesRegex(ValueError, "Invalid manifest signature"):
                    m.authenticate(raw, invalid, pub, digest, platform, pins)
        finally:
            os.close(fd)

    def test_host_detection(self):
        from unittest.mock import patch
        with patch("platform.freedesktop_os_release",return_value={"ID":"ubuntu","VERSION_ID":"24.04"}), patch("platform.machine",return_value="x86_64"):
            self.assertEqual(m.host_platform(),"ubuntu-24.04-amd64")
        with patch("platform.freedesktop_os_release",return_value={"ID":"debian","VERSION_ID":"12"}):
            with self.assertRaises(ValueError): m.host_platform()
