"""Managed CPTR tunnel must remain separate from the sealed local release."""
import importlib.util
import os
from pathlib import Path
import socket
import tempfile
import unittest

PATH = Path(__file__).resolve().parents[1] / "oneclick/openai-tunnel-runtime.py"
SPEC = importlib.util.spec_from_file_location("openai_tunnel_runtime", PATH)

class TunnelRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.m = importlib.util.module_from_spec(SPEC)
        SPEC.loader.exec_module(self.m)

    def test_unit_uses_authenticated_discovery_and_boot_dependencies(self):
        unit = self.m.render_unit(18787, 18788)
        self.assertIn("Requires=cptr-mcp.service", unit)
        self.assertIn("After=cptr-mcp.service network-online.target", unit)
        self.assertIn("WantedBy=multi-user.target", unit)
        self.assertIn("http://127.0.0.1:18787/mcp", unit)
        self.assertIn("--health.listen-addr 127.0.0.1:18788", unit)
        self.assertIn("--mcp.oauth-discovery=disabled", unit)
        self.assertIn("--mcp.startup-wait-timeout=60s", unit)
        self.assertIn("--mcp.extra-headers", unit)
        self.assertIn("--mcp.discovery-extra-headers", unit)
        self.assertIn("file:%d/mcp.header", unit)
        self.assertIn("file:%d/runtime.key", unit)
        self.assertNotIn("/opt/cptr/releases/", unit)
        self.assertNotIn("8080", unit)
        self.assertNotIn("8765", unit)

    def test_actual_collision_and_protected_ports(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            occupied = listener.getsockname()[1]
            selected = self.m.select_health_port({"backend":8000, "mcp":8787},
                         candidates=[8080, 8765, 8000, 8787, occupied, 18788, 18789])
            self.assertNotIn(selected, {8080,8765,8000,8787,occupied})

    def test_credentials_distinct_tunnel_and_restricted_key(self):
        tunnel="tunnel_"+ "a"*32
        old="tunnel_"+ "b"*32
        valid="sk-"+ "c"*40
        self.assertEqual(self.m.credential_files(tunnel, valid, "d"*64, old)["runtime.key"],
                         (valid+"\n").encode())
        for bad in ("sk-admin-"+"e"*40, "sk-REPLACE", "invalid\nX=1"):
            with self.assertRaises(ValueError):
                self.m.credential_files(tunnel,bad,"d"*64,old)
        with self.assertRaises(ValueError):
            self.m.credential_files(old,valid,"d"*64,old)
        self.assertNotIn(valid.encode(), self.m.credential_files(tunnel,valid,"d"*64,old)["tunnel.env"])

    def test_persistent_protected_identity_cannot_be_reused_by_root(self):
        import hashlib
        from unittest.mock import patch
        old="tunnel_"+"a"*32
        with tempfile.TemporaryDirectory() as tmp:
            config=Path(tmp)
            (config/"protected-tunnel-id.sha256").write_text(hashlib.sha256(old.encode()).hexdigest()+"\n")
            (config/"protected-tunnel-id.sha256").chmod(0o600)
            original=self.m.read_file
            with patch.object(self.m,"CONFIG",config),patch.object(self.m,"read_file",side_effect=lambda path,**kw: original(path,uid=os.getuid(),**kw)):
                with self.assertRaises(ValueError):self.m.check_protected_identity(old)
                self.m.check_protected_identity("tunnel_"+"b"*32)

    def test_manage_entrypoint_bound_to_known_release(self):
        script=self.m.manage_script("/opt/cptr/releases/fixture").decode()
        self.assertIn('configure|activate|status',script)
        self.assertIn('--openai-tunnel "$1" /opt/cptr/releases/fixture',script)
        self.assertNotIn('runtime.key',script)
        with self.assertRaises(ValueError):
            self.m.manage_script("/opt/cptr/releases/a;evil")

    def test_private_umask_directory_creation_and_interrupted_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent=Path(tmp)
            old=os.umask(0o077)
            try:
                new=parent/"new"
                self.m.ensure_dir(new,0o755,uid=os.getuid())
                self.assertEqual(new.stat().st_mode&0o777,0o755)
                interrupted=parent/"interrupted"
                interrupted.mkdir(mode=0o700)
                self.m.ensure_dir(interrupted,0o755,uid=os.getuid(),recover_private=True)
                self.assertEqual(interrupted.stat().st_mode&0o777,0o755)
                foreign=parent/"foreign"
                foreign.mkdir(mode=0o700)
                (foreign/"existing").write_text("preserve")
                with self.assertRaises(ValueError):
                    self.m.ensure_dir(foreign,0o755,uid=os.getuid(),recover_private=True)
                self.assertEqual((foreign/"existing").read_text(),"preserve")
            finally:os.umask(old)

    def test_atomic_publish_idempotent_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"credential"
            self.m.ensure_file(path,b"first\n",0o600,uid=os.getuid())
            self.m.ensure_file(path,b"first\n",0o600,uid=os.getuid())
            with self.assertRaises(ValueError):
                self.m.ensure_file(path,b"second\n",0o600,uid=os.getuid())
            self.assertEqual(path.read_bytes(),b"first\n")
            self.assertEqual(path.stat().st_mode&0o777,0o600)

if __name__=="__main__":unittest.main()
