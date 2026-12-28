import importlib.util
import json
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "oneclick"


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


extract = load("extract-tunnel").extract
configure = load("configure-tunnel").configure


class TunnelTests(unittest.TestCase):
    def test_archive_and_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "archive.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("../../tunnel-client", b"fixture")
            target = root / "binary"
            extract(archive, target)
            self.assertEqual(target.read_bytes(), b"fixture")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)
            with self.assertRaises(FileExistsError):
                extract(archive, target)

    def test_symlink_and_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "archive.zip"
            with zipfile.ZipFile(archive, "w") as z:
                entry = zipfile.ZipInfo("tunnel-client")
                entry.create_system = 3
                entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                z.writestr(entry, "/etc/passwd")
            with self.assertRaises(ValueError):
                extract(archive, root / "binary")
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("a/tunnel-client", b"a")
                z.writestr("b/tunnel-client", b"b")
            with self.assertRaises(ValueError):
                extract(archive, root / "binary")
            self.assertFalse((root / "binary").exists())

    def test_profile_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "units").mkdir()
            (root / "mcp.env").write_text("HOST=127.0.0.1\nPORT=18787\nMCP_ACCESS_TOKEN=" + "a" * 64 + "\n")
            key = "sk-" + "b" * 40
            tunnel = "tunnel_" + "c" * 32
            with self.assertRaises(ValueError):
                configure(root, tunnel, "sk-admin-" + "b" * 40)
            (root / "units/cptr-tunnel.service").touch()
            with self.assertRaises(FileExistsError):
                configure(root, tunnel, key)
            self.assertFalse((root / "runtime.key").exists())
            (root / "units/cptr-tunnel.service").unlink()
            configure(root, tunnel, key)
            profile = json.loads((root / "tunnel.yaml").read_text())
            self.assertEqual(profile["control_plane"]["api_key"], "file:" + str(root / "runtime.key"))
            self.assertEqual(profile["mcp"]["server_urls"][0]["url"], "http://127.0.0.1:18787/mcp")
            self.assertNotIn(key, (root / "tunnel.yaml").read_text())
            for name in ("runtime.key", "mcp.header", "tunnel.yaml"):
                self.assertEqual(stat.S_IMODE((root / name).stat().st_mode), 0o600)
            with self.assertRaises(FileExistsError):
                configure(root, tunnel, key)
            self.assertEqual((root / "runtime.key").read_text(), key + "\n")


if __name__ == "__main__":
    unittest.main()
