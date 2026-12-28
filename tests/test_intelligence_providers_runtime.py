import hashlib, json, runpy, unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]/"oneclick"
m=runpy.run_path(str(ROOT/"intelligence-providers-runtime.py"))

class ProviderRuntimeTests(unittest.TestCase):
    def test_lock_pins_all_registry_dependencies(self):
        p=ROOT/"intelligence-providers-lock.json"
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),m["LOCK"])
        lock=json.loads(p.read_text())
        package=json.loads((ROOT/"intelligence-providers-package.json").read_text())
        self.assertEqual(lock["packages"][""]["dependencies"],package["dependencies"])
        for name,entry in lock["packages"].items():
            if not name:continue
            self.assertTrue(entry["integrity"].startswith("sha512-"),name)
            self.assertTrue(entry["resolved"].startswith("https://registry.npmjs.org/"),name)
        self.assertIn("--ignore-scripts",(ROOT/"build-language-providers.sh").read_text())
    def test_existing_generation_is_verified_without_build(self):
        ensure=m["ensure"]
        with patch.object(ensure.__globals__["os"].path,"lexists",return_value=True),patch.dict(ensure.__globals__,{"verify_runtime":Mock(),"ensure_launchers":Mock(),"verify_launchers":Mock(),"install":Mock()}):
            ensure()
            ensure.__globals__["verify_runtime"].assert_called_once()
            ensure.__globals__["ensure_launchers"].assert_called_once()
            ensure.__globals__["verify_launchers"].assert_called_once()
            ensure.__globals__["install"].assert_not_called()
    def test_launchers_target_only_managed_runtime(self):
        for name in m["NAMES"]:
            code=m["launcher_text"](name)
            self.assertIn(str(m["GEN"]),code)
            self.assertIn('"$@"',code)
            self.assertNotIn("/home/",code)
if __name__=="__main__":unittest.main()
