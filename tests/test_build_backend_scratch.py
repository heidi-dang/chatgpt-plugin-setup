"""Unprivileged build tests use private scratch, not sealed release data."""
import json, os, pathlib, subprocess, tempfile, unittest
BASE=pathlib.Path(__file__).resolve().parents[1]/'oneclick'
class BuildScratchTests(unittest.TestCase):
    def test_scratch_isolated_and_failure_preserved(self):
        for fail in (False,True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as d:
                root=pathlib.Path(d);bin=root/'.venv/bin';bin.mkdir(parents=True)
                python=bin/'python';python.write_text('#!/usr/bin/python3\nimport os,sys,json,pathlib\np=pathlib.Path(os.environ["CPTR_DATA_DIR"]); t=pathlib.Path(os.environ["TMPDIR"]); assert p.parent==t and p.is_dir() and t.stat().st_mode&0o777==0o700; pathlib.Path("scratch-receipt").write_text(str(t)); sys.exit(42 if "pytest" in sys.argv and '+str(fail)+' else 0)\n');python.chmod(0o700)
                result=subprocess.run(['/bin/bash',str(BASE/'run-backend-build-tests.sh'),str(root)],capture_output=True,text=True)
                self.assertEqual(result.returncode,42 if fail else 0,result.stderr)
                path=pathlib.Path((root/'scratch-receipt').read_text());self.assertNotEqual(path.parent,root);self.assertFalse((root/'test-data').exists())
                self.assertEqual(path.exists(),fail)
                if fail:
                    # Test-generated scratch only, never a pre-existing path.
                    import shutil;shutil.rmtree(path)
if __name__=='__main__':unittest.main()
