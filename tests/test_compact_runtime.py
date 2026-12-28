"""Compact newly generated build stages without deleting build evidence."""
import importlib.util
from pathlib import Path
import json
import os
import tempfile
import unittest

spec=importlib.util.spec_from_file_location("compact",Path(__file__).resolve().parents[1]/"oneclick/compact-runtime.py")
c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)

class CompactTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask,os.umask(0o077))
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.stage=self.root/"candidate";self.stage.mkdir(mode=0o700)
        for name in c.ONLY_BUILD:
            p=self.stage/name;p.mkdir(parents=True)
            (p/"evidence.txt").write_text(name)
        for name in ("computer/cptr/frontend/build/index.html","extension/dist/manifest.json",
                     "plugin/node_modules/runtime/package.json","plugin/dist/server/index.js","computer/.venv/bin/cptr"):
            p=self.stage/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(name)
    def test_preserves_generated_directories_and_runtime(self):
        archive=c.compact(self.stage)
        self.assertEqual(archive.parent,self.root)
        for name in c.ONLY_BUILD:
            self.assertFalse((self.stage/name).exists())
            self.assertEqual((archive/name/"evidence.txt").read_text(),name)
        self.assertTrue((self.stage/"plugin/node_modules/runtime/package.json").is_file())
        self.assertTrue((self.stage/"computer/cptr/frontend/build/index.html").is_file())
        receipt=json.loads((self.stage/"compact-runtime.json").read_text())
        self.assertEqual(receipt["archive"],archive.name)
        self.assertEqual(receipt["phase"],"archived")
    def test_rejects_sealed_or_pending_build_before_any_move(self):
        for marker in ("build-complete","build-complete.pending"):
            p=self.stage/marker;p.touch()
            with self.assertRaises(ValueError):c.compact(self.stage)
            self.assertTrue(all((self.stage/n).is_dir() for n in c.ONLY_BUILD))
            p.unlink()
    def test_rejects_symlink_before_any_move(self):
        path=self.stage/c.ONLY_BUILD[-1]
        path.rename(path.with_name("retained"))
        path.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(ValueError):c.compact(self.stage)
        self.assertTrue((self.stage/c.ONLY_BUILD[0]).is_dir())
    def test_rejects_runtime_link_into_build_only_tree(self):
        (self.stage/"plugin/node_modules/linked").symlink_to(
            self.stage/c.ONLY_BUILD[0]/"evidence.txt")
        with self.assertRaisesRegex(ValueError,"symlink"):
            c.compact(self.stage)
        self.assertTrue((self.stage/c.ONLY_BUILD[0]).is_dir())

    def test_rejects_group_writable_input(self):
        (self.stage/c.ONLY_BUILD[0]).chmod(0o770)
        with self.assertRaises(ValueError):c.compact(self.stage)
        self.assertTrue((self.stage/c.ONLY_BUILD[1]).is_dir())
    def test_interrupted_archive_retains_each_owned_directory_and_intent(self):
        def fail(point):
            if point=="moved:0":raise RuntimeError("crash")
        with self.assertRaisesRegex(RuntimeError,"crash"):c.compact(self.stage,fault=fail)
        archives=list(self.root.glob(".candidate.build-evidence-*"))
        self.assertEqual(len(archives),1)
        archive=archives[0]
        self.assertTrue((archive/c.ONLY_BUILD[0]/"evidence.txt").is_file())
        self.assertTrue((self.stage/c.ONLY_BUILD[1]/"evidence.txt").is_file())
        self.assertTrue((archive/"intent.json").is_file())
        self.assertFalse((self.stage/"compact-runtime.json").exists())

if __name__=="__main__":unittest.main()
