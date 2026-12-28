import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

BASE=Path(__file__).resolve().parents[1]/'oneclick'
OLD=('a'*64,'b'*64); NEW=('c'*64,'b'*64)

def load(name):
    spec=importlib.util.spec_from_file_location(name,BASE/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

class RotationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.opt=self.root/'opt';self.opt.mkdir(mode=0o700)
        self.live=self.opt/'cptr-toolchain'
        self.candidate=self.opt/('cptr-toolchain-candidate-'+NEW[0][:16]+'-'+NEW[1][:16])
        self.archive=self.opt/('.cptr-toolchain-retired-'+OLD[0][:16]+'-'+OLD[1][:16])
        self.prov=load('toolchain-provenance')
        for path,label,approved in ((self.live,'old',OLD),(self.candidate,'new',NEW)):
            path.mkdir(mode=0o700);(path/'payload').write_text(label);(path/'payload').chmod(0o600)
            self.prov.seal(path,list(approved),os.getuid())
    def run_rotate(self,**kwargs):
        return load('rotate-development-toolchain').rotate(self.opt,OLD,NEW,uid=os.getuid(),**kwargs)
    def test_atomic_exchange_preserves_verified_original_and_replays(self):
        self.assertEqual(self.run_rotate(),self.archive)
        self.prov.verify(self.live,list(NEW),os.getuid());self.prov.verify(self.archive,list(OLD),os.getuid())
        self.assertEqual((self.archive/'payload').read_text(),'old');self.assertFalse(self.candidate.exists())
        self.assertEqual(self.run_rotate(),self.archive)
    def test_interruption_after_exchange_reconciles_without_second_exchange(self):
        def fail(point):
            if point=='exchanged':raise RuntimeError('interrupted')
        with self.assertRaisesRegex(RuntimeError,'interrupted'):self.run_rotate(fault=fail)
        self.prov.verify(self.live,list(NEW),os.getuid());self.prov.verify(self.candidate,list(OLD),os.getuid())
        self.run_rotate();self.prov.verify(self.archive,list(OLD),os.getuid())
    def test_tampered_candidate_or_foreign_archive_never_replaces_live(self):
        (self.candidate/'payload').write_text('tampered')
        with self.assertRaises(ValueError):self.run_rotate()
        self.prov.verify(self.live,list(OLD),os.getuid());self.assertFalse(self.archive.exists())
        (self.candidate/'payload').write_text('new');self.archive.mkdir(mode=0o700)
        with self.assertRaises(ValueError):self.run_rotate()
        self.prov.verify(self.live,list(OLD),os.getuid())
if __name__=='__main__':unittest.main()
