import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
spec = importlib.util.spec_from_file_location("resume", Path(__file__).resolve().parents[1]/"oneclick/validate-resume-bundle.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class ResumeTests(unittest.TestCase):
    def test_resume_and_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp)
            bundle = release/"bundle"
            (bundle/"units").mkdir(parents=True)
            token = release/"token"
            token.write_bytes(b"CPTR_API_TOKEN="+b"a"*64+b"\n")
            env = bundle/"mcp.env"
            env.write_bytes(token.read_bytes())
            env.chmod(0o600)
            for name, path in (("cptr-backend","computer/.venv/bin/cptr"),("cptr-mcp","plugin/dist/server/index.js")):
                node = "/opt/cptr-toolchain/bin/node" if Path("/opt/cptr-toolchain/bin/node").is_file() else "/usr/bin/node"
                command = str(release/path)+" run --host 127.0.0.1 --port 8000 --headless" if name == "cptr-backend" else node+" "+str(release/path)
                (bundle/"units"/(name+".service")).write_text("ExecStart="+command+"\n")
            (release/"build-complete").write_text("fixture")
            for name in ("backend.env","STATUS","tunnel.zip","tunnel-client"):
                (bundle/name).write_text("fixture")
            (bundle/"STATUS").chmod(0o662)
            with self.assertRaisesRegex(ValueError, r"STATUS.*mode=0662"):
                mod.integrity.seal(release, bundle)
            (bundle/"STATUS").chmod(0o600)
            mod.integrity.seal(release, bundle)
            (bundle/"STATUS").write_text("changed")
            with self.assertRaises(ValueError):
                mod.validate(release, token, os.getuid())
            (bundle/"STATUS").write_text("fixture")
            mod.validate(release, token, os.getuid())
            token.write_bytes(b"CPTR_API_TOKEN="+b"b"*64+b"\n")
            with self.assertRaises(ValueError):
                mod.validate(release, token, os.getuid())
            token.write_bytes(env.read_bytes())
            (bundle/"link").symlink_to(token)
            with self.assertRaises(ValueError):
                mod.validate(release, token, os.getuid())
            (bundle/"link").unlink()
            other = release/"other-token"
            other.write_bytes(env.read_bytes())
            token.unlink()
            token.symlink_to(other)
            with self.assertRaisesRegex(ValueError, "Unsafe recovery token"):
                mod.validate(release, token, os.getuid())
            token.unlink()
            token.write_bytes(env.read_bytes())
            bundle.rename(release/"saved-bundle")
            bundle.symlink_to(release/"saved-bundle", target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "Recovery bundle must be an existing directory"):
                mod.validate(release, token, os.getuid())

if __name__ == "__main__":
    unittest.main()
