import hashlib,io,json,runpy,tarfile,tempfile,unittest
from pathlib import Path
m=runpy.run_path(str(Path(__file__).resolve().parents[1]/'oneclick/language-tools-runtime.py'))
class LanguageRuntimeTests(unittest.TestCase):
    def archive(self, members=None):
        package={'name':'pyright','version':'1.1.414','bin':{'pyright':'index.js','pyright-langserver':'langserver.index.js'}}
        data=[('package/package.json',json.dumps(package).encode()),('package/index.js',b'cli'),('package/langserver.index.js',b'lsp')]
        stream=io.BytesIO()
        with tarfile.open(fileobj=stream,mode='w:gz') as t:
            for name,content in data+(members or []):
                i=tarfile.TarInfo(name);i.size=len(content);t.addfile(i,io.BytesIO(content))
        return stream.getvalue()
    def test_archive_extracts_only_pinned_entrypoints(self):
        with tempfile.TemporaryDirectory() as d:
            root=m['unpack_pyright'](self.archive(),Path(d))
            self.assertEqual((root/'langserver.index.js').read_bytes(),b'lsp')
    def test_private_stage_does_not_propagate_default_acl(self):
        import os,shutil,stat,subprocess
        if shutil.which("setfacl") is None:
            self.skipTest("setfacl unavailable")
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["setfacl","-d","-m","u::rwx,g::rwx,o::---",d],check=True)
            stage=m["private_stage"](d,"fresh-")
            root=m["unpack_pyright"](self.archive([("package/nested/deep/file.js",b"x")]),stage)
            self.assertEqual(stat.S_IMODE(stage.stat().st_mode),0o700)
            self.assertNotEqual(os.getxattr(d,"system.posix_acl_default"),b"")
            for item in root.rglob("*"):
                self.assertEqual(item.stat().st_mode&0o022,0,str(item))
            with self.assertRaises(OSError):
                os.getxattr(stage,"system.posix_acl_default")
    def test_staged_supervisor_has_working_guardian(self):
        import os,subprocess,sys
        source=Path(__file__).resolve().parents[1]/"oneclick"
        for names in (("build-fdx-runtime.sh","fdx-dependency-resolution.patch"),
                      ("build-language-providers.sh","intelligence-providers-package.json","intelligence-providers-lock.json")):
            with self.subTest(names=names), tempfile.TemporaryDirectory() as d:
                stage=m["private_stage"](d,"build-")
                m["stage_supervised_build"](stage,source,names,os.getuid(),os.getgid())
                for name in ("supervise-build.py","guard-build-group.py",*names):
                    self.assertEqual((stage/name).stat().st_mode&0o777,0o555)
                status=stage/"build.status.json"
                result=subprocess.run([sys.executable,"-IB",str(stage/"supervise-build.py"),
                                       str(status),"10","/bin/true"],timeout=20)
                self.assertEqual(result.returncode,0)
                self.assertEqual(json.loads(status.read_text()),
                                 {"state":"finished","exit_code":0,"reason":"exited"})
    def test_traversal_and_duplicate_rejected(self):
        for member in ('package/../../escape','/tmp/escape','package/index.js'):
            with self.subTest(member=member), tempfile.TemporaryDirectory() as d:
                with self.assertRaises(ValueError):m['unpack_pyright'](self.archive([(member,b'x')]),Path(d))
    def test_digest_and_size_checked(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'archive';p.write_bytes(b'abc')
            spec={'size':3,'sha256':hashlib.sha256(b'abc').hexdigest()}
            self.assertEqual(m['verified_bytes'](p,spec),b'abc')
            with self.assertRaises(ValueError):m['verified_bytes'](p,{**spec,'sha256':'0'*64})
    def test_fdx_provenance_rejects_wrong_source_or_toolchain(self):
        pin={"source":m["FDX_SOURCE"],"cargo_lock":m["FDX_LOCK"],"rust":m["FDX_RUST"],"patch":m["FDX_PATCH"],"source_tree":m["FDX_TREE"],"sha256":"a"*64,"size":123}
        self.assertEqual(m["fdx_receipt"](pin),pin)
        for key,value in (("source","0"*40),("cargo_lock","0"*64),("rust","1.0.0"),("patch","0"*64),("source_tree","0"*40),("size",0)):
            with self.assertRaises(ValueError):m["fdx_receipt"]({**pin,key:value})

    def test_patched_source_receipt_required_for_new_install(self):
        pin={"source":m["FDX_SOURCE"],"cargo_lock":m["FDX_LOCK"],"rust":m["FDX_RUST"],"sha256":"a"*64,"size":123}
        with self.assertRaises(ValueError):m["fdx_receipt"](pin)
        self.assertEqual(m["fdx_receipt"](pin,True),pin)
        old={**pin,"patch":m["FDX_PREVIOUS_PATCH"],"source_tree":m["FDX_PREVIOUS_TREE"]}
        with self.assertRaises(ValueError):m["fdx_receipt"](old)
        self.assertEqual(m["fdx_receipt"](old,True),old)

        patch=Path(__file__).resolve().parents[1]/"oneclick/fdx-dependency-resolution.patch"
        self.assertEqual(hashlib.sha256(patch.read_bytes()).hexdigest(),m["FDX_PATCH"])

    def test_installer_host_adapter_ensures_and_verifies_both_tools(self):
        from unittest.mock import Mock
        a=runpy.run_path(str(Path(__file__).resolve().parents[1]/"oneclick/installer-resource-adapters.py"))
        host=a["Host"](); g=host.apply.__globals__
        calls=[]; g["python"]=lambda *args:calls.append(args);g["script"]=lambda *args:calls.append(args)
        mock=Mock();mock.run.return_value.returncode=0;g["subprocess"]=mock
        host.apply({});host.verify({})
        self.assertEqual(calls,[("provision-host.sh","--resume-host-provisioning"),
                                ("language-tools-runtime.py","ensure-all"),
                                ("host-provision-transaction.py","--verify"),
                                ("language-tools-runtime.py","verify-all")])

    def test_existing_valid_tools_do_not_download_or_rebuild(self):
        from unittest.mock import Mock
        f=m["ensure_all"];g=f.__globals__;real_exists=g["os"].path.lexists
        with unittest.mock.patch.object(g["os"].path,"lexists",return_value=True), \
             unittest.mock.patch.dict(g,{"verify_pyright":Mock(),"ensure_fdx":Mock(),
                                         "publish_pyright":Mock(),"acquire_pyright":Mock(),"provider_runtime":Mock()},clear=False):
            f();g["verify_pyright"].assert_called_once();g["ensure_fdx"].assert_called_once()
            g["acquire_pyright"].assert_not_called();g["publish_pyright"].assert_not_called();g["provider_runtime"].assert_called_once_with("ensure")
if __name__=='__main__':unittest.main()
