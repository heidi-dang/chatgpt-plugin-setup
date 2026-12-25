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
                (bundle/"units"/(name+".service")).write_text(str(release/path))
            mod.validate(release, token, os.getuid())
            token.write_bytes(b"CPTR_API_TOKEN="+b"b"*64+b"\n")
            with self.assertRaises(ValueError):
                mod.validate(release, token, os.getuid())
            token.write_bytes(env.read_bytes())
            (bundle/"link").symlink_to(token)
            with self.assertRaises(ValueError):
                mod.validate(release, token, os.getuid())

if __name__ == "__main__":
    unittest.main()
