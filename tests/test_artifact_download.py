import hashlib
import http.server
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from artifact_test_support import fixture_acquire, fixture_prepare, tls_server
spec = importlib.util.spec_from_file_location("download",Path(__file__).resolve().parents[1]/"oneclick/artifact-download.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)
class Response(io.BytesIO):
    status=200
    headers={}
class Opener:
    def open(self,request,timeout):
        return Response(request.full_url.rsplit("/",1)[-1].encode())
class DownloadTests(unittest.TestCase):
    def test_parallel_and_cached(self):
        artifacts=[dict(name=n,url="https://example.invalid/"+n,size=len(n),sha256=hashlib.sha256(n.encode()).hexdigest()) for n in ("one","two","three")]
        with tempfile.TemporaryDirectory() as root:
            cold=fixture_acquire(d, root,{"artifacts":artifacts},opener=Opener())
            self.assertEqual(sum(x["bytes_received"] for x in cold),11)
            warm=fixture_acquire(d, root,{"artifacts":artifacts},opener=Opener())
            self.assertTrue(all(x["cache_hit"] and x["bytes_received"]==0 for x in warm))
    def test_truncation_and_http(self):
        a=dict(name="x",url="https://example.invalid/x",size=2,sha256=hashlib.sha256(b"xx").hexdigest())
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError): fixture_acquire(d, root,{"artifacts":[a]},opener=Opener())
            a["url"]="http://example.invalid/x"
            with self.assertRaises(ValueError): fixture_acquire(d, root,{"artifacts":[a]},opener=Opener())

    def test_parallel_pipeline_resumes(self):
        data=b"abcdef"
        a=dict(name="a",url="https://example.invalid/a",size=6,sha256=hashlib.sha256(data).hexdigest())
        class RangeOpener:
            def open(self,request,timeout):
                self.range=request.get_header("Range")
                r=Response(b"def")
                r.status=206
                r.headers={"Content-Range":"bytes 3-5/6"}
                return r
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/(".partial-"+a["sha256"])
            p.write_bytes(b"abc")
            p.chmod(0o600)
            opener=RangeOpener()
            result=fixture_acquire(d, root,{"artifacts":[a]},opener=opener)
            self.assertEqual(opener.range,"bytes=3-")
            self.assertEqual(result[0]["bytes_received"],3)
            self.assertEqual((Path(root)/a["sha256"]).read_bytes(),data)

    def test_loopback_redirect_forbidden_in_worker(self):
        data=b"abcdef"
        a=dict(name="a",url="https://example.invalid/a",size=6,sha256=hashlib.sha256(data).hexdigest())
        class RedirectHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location","https://example.invalid/elsewhere")
                self.send_header("Content-Length","0")
                self.end_headers()
        with tls_server(RedirectHandler) as port:
            a = dict(a, url=f"https://127.0.0.1:{port}/a")
            with tempfile.TemporaryDirectory() as root:
                with self.assertRaisesRegex(ValueError,"redirects forbidden"):
                    d.acquire_all(root,{"artifacts":[a]})
                self.assertFalse((Path(root)/a["sha256"]).exists())

    def test_authentication_precedes_acquisition(self):
        from unittest.mock import patch
        with patch.object(d,"acquire_all") as acquire, patch("platform.freedesktop_os_release",return_value={"ID":"ubuntu","VERSION_ID":"24.04"}), patch("platform.machine",return_value="x86_64"):
            with self.assertRaisesRegex(ValueError,"Untrusted key"):
                d.acquire_authenticated("/nonexistent",b"{}",b"bad",b"key","0"*64,{})
            acquire.assert_not_called()

    def test_signed_preparation(self):
        import json, subprocess, os, tarfile
        from unittest.mock import patch
        pins=dict.fromkeys(("backend","plugin","extension"),"a"*40)
        platform="ubuntu-24.04-amd64"
        buf=io.BytesIO()
        with tarfile.open(fileobj=buf,mode="w:gz") as tar:
            entry=tarfile.TarInfo("hello")
            entry.size=3
            tar.addfile(entry,io.BytesIO(b"abc"))
        payload=buf.getvalue()
        key=subprocess.run(["/usr/bin/openssl","genpkey","-algorithm","EC","-pkeyopt","ec_paramgen_curve:P-256"],capture_output=True,check=True).stdout
        fd=os.memfd_create("test-only-key")
        try:
            os.write(fd,key)
            def sign(*args,data=None):
                os.lseek(fd,0,0)
                return subprocess.run(["/usr/bin/openssl",*args],input=data,capture_output=True,check=True,pass_fds=(fd,)).stdout
            path=f"/proc/self/fd/{fd}"
            pub=sign("pkey","-in",path,"-pubout")
            for case in ("valid","receipt","sbom","tampered","signature","platform","limit"):
                with self.subTest(case=case), tempfile.TemporaryDirectory() as root:
                    cache=Path(root)/"cache"
                    cache.mkdir(mode=0o700)
                    receipt={"qualified":True,"sources":pins,"platform":platform,"release_sha256":hashlib.sha256(payload).hexdigest()}
                    if case=="receipt": receipt["qualified"]=False
                    blobs={"release.tar.gz":payload,"qualification.json":json.dumps(receipt).encode(),"sbom.json":json.dumps({"bomFormat":"CycloneDX","components":[{"name":"fixture"}]} if case!="sbom" else {}).encode()}
                    artifacts=[dict(name=n,url="https://example.invalid/"+n,size=len(b),sha256=hashlib.sha256(b).hexdigest()) for n,b in blobs.items()]
                    raw=json.dumps(dict(version=1,platform=platform if case!="platform" else "other",sources=pins,qualified=True,artifacts=artifacts)).encode()
                    sig=sign("dgst","-sha256","-sign",path,data=raw)
                    if case=="signature": sig=b"bad"
                    if case=="tampered": blobs["release.tar.gz"]=b"x"*len(payload)
                    class Fixture:
                        def open(self,request,timeout):
                            return Response(blobs[request.full_url.rsplit("/",1)[-1]])
                    with patch("platform.freedesktop_os_release",return_value={"ID":"ubuntu","VERSION_ID":"24.04"}),patch("platform.machine",return_value="x86_64"):
                        args=(cache,Path(root)/"out",raw,sig,pub,hashlib.sha256(pub).hexdigest(),pins)
                        if case=="valid":
                            result=fixture_prepare(d, *args,max_bytes=3,opener=Fixture())
                            self.assertEqual(result["state"],"prepared_unsealed")
                            self.assertEqual((Path(root)/"out/hello").read_bytes(),b"abc")
                        else:
                            with self.assertRaises(ValueError):
                                fixture_prepare(d, *args,max_bytes=0 if case=="limit" else 3,opener=Fixture())
                            self.assertFalse((Path(root)/"out/hello").exists())
        finally:
            os.close(fd)
