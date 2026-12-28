"""Private connector overlay must preserve the original sealed MCP endpoint."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
SPEC=importlib.util.spec_from_file_location("connector_runtime",Path(__file__).resolve().parents[1]/"oneclick/tunnel-connector-runtime.py")
class ConnectorTests(unittest.TestCase):
    def setUp(self):
        self.m=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(self.m)
    def test_dist_hash_and_symlink_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/"server").mkdir();p=root/"server/index.js";p.write_bytes(b"one")
            digest,files=self.m.inventory(root)
            self.assertEqual(len(files),1)
            p.write_bytes(b"two")
            self.assertNotEqual(self.m.inventory(root)[0],digest)
            (root/"external").symlink_to("/etc/passwd")
            with self.assertRaises(ValueError):self.m.inventory(root)
    def test_atomic_bound_profile_upgrade_and_rollback(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"profile"
            path.write_bytes(b"old");path.chmod(0o600)
            reader=self.m.T["read_file"]
            with patch.dict(self.m.T,{"read_file":lambda p,**kw: reader(p,uid=os.getuid(),**kw)}):
                self.m.replace_bound(path,b"old",b"new",0o600)
                self.assertEqual(path.read_bytes(),b"new")
                self.m.replace_bound(path,b"old",b"new",0o600)
                with self.assertRaises(ValueError):self.m.replace_bound(path,b"foreign",b"unknown",0o600)
                self.m.replace_bound(path,b"new",b"old",0o600)
                self.assertEqual(path.read_bytes(),b"old")

    def test_scoped_access_does_not_alter_transport_or_grant_external_root_or_delegation(self):
        import hashlib
        from unittest.mock import patch
        old=b"CPTR_API_TOKEN=original\nMCP_ACCESS_TOKEN=existing\nPORT=8789\n"
        key="a"*64
        plan={"port":8789,"scopes":self.m.ASUS_SCOPES,"key_digest":hashlib.sha256(key.encode()).hexdigest()}
        with patch.object(self.m,"base_env",return_value=old):
            new=self.m.scoped_env(8789,plan,key)
            self.assertIn(b"MCP_ACCESS_TOKEN=existing\n",new)
            self.assertIn(b"CPTR_API_TOKEN="+key.encode()+b"\n",new)
            self.assertNotIn(b"original",new)
            for bad in ("coding:write","command:external","autonomous:run"):
                with self.assertRaises(ValueError):
                    self.m.scoped_env(8789,{**plan,"scopes":[*plan["scopes"],bad]},key)

    def test_connector_unit_and_tunnel_dropin(self):
        commit="a"*40
        u=self.m.connector_unit(commit)
        d=self.m.tunnel_dropin(8789,8788)
        self.assertIn("Requires=cptr-backend.service",u)
        self.assertIn("User=cptr",u)
        self.assertIn("Requires=cptr-tunnel-mcp.service",d)
        self.assertIn("127.0.0.1:8789/mcp",d)
        self.assertIn("127.0.0.1:8788",d)
        self.assertIn("file:%d/mcp.header",d)
        self.assertIn("--mcp.discovery-extra-headers",d)
        self.assertNotIn("8765",d)
        self.assertNotIn("8080",d)
if __name__=="__main__":unittest.main()
