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
