"""Legacy retirement requires old-boot evidence and preserves every original byte."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

BASE = Path(__file__).resolve().parents[1] / 'oneclick'
OLD = '11111111-1111-4111-8111-111111111111'
NEW = '22222222-2222-4222-8222-222222222222'


class RetirementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for path in ('var/lib/cptr-oneclick', 'opt/cptr/releases'):
            p = self.root / path
            p.mkdir(parents=True)
            for parent in (p, *p.parents):
                if parent == self.root: break
                parent.chmod(0o700)
        self.release = self.root / 'opt/cptr/releases/legacy'
        self.release.mkdir(mode=0o700)
        (self.release / 'partial').write_bytes(b'preserve partial')
        self.status = Path(str(self.release) + '.status.json')
        self.status.write_text(json.dumps({'state':'running','pid':1234}))
        self.status.chmod(0o600)
        self.journal = self.root / 'var/lib/.cptr-development-pipeline.json'
        self.journal.write_text(json.dumps({'version':1,'stage':'build-intent','release':'/opt/cptr/releases/legacy',
            'node':'22.14.0','node_digest':'a'*64,'uv_digest':'b'*64,
            'binding':{'uid':os.getuid(),'gid':os.getgid(),'name':'fixture','tuple':' '.join(['a'*40]*3)}}))
        self.journal.chmod(0o600)
        self.jhash = hashlib.sha256(self.journal.read_bytes()).hexdigest()
        self.rhash = hashlib.sha256(self.status.read_bytes()).hexdigest()
        self.boot_time = int(time.time()) + 60

    def module(self):
        spec = importlib.util.spec_from_file_location('retire', BASE / 'retire-legacy-development.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

    def run_retire(self, **kwargs):
        return self.module().retire(root=self.root, root_uid=os.getuid(), previous_boot=OLD,
            journal_digest=self.jhash, receipt_digest=self.rhash, current_boot=kwargs.pop('current_boot',NEW),
            boot_time=kwargs.pop('boot_time',self.boot_time), **kwargs)

    def test_old_boot_retirement_preserves_contents_and_idempotently_replays(self):
        result = self.run_retire()
        self.assertFalse(self.journal.exists()); self.assertFalse(self.release.exists()); self.assertFalse(self.status.exists())
        self.assertEqual(hashlib.sha256((result['journal_archive']).read_bytes()).hexdigest(),self.jhash)
        self.assertEqual(hashlib.sha256((result['receipt_archive']).read_bytes()).hexdigest(),self.rhash)
        self.assertEqual((result['release_archive']/'partial').read_bytes(),b'preserve partial')
        self.assertEqual(self.run_retire(),result)

    def test_same_boot_or_new_receipt_or_installed_host_refused_without_mutation(self):
        for args in ({'current_boot':OLD},{'boot_time':int(time.time())-60}):
            with self.assertRaises(ValueError): self.run_retire(**args)
            self.assertTrue(self.release.exists());self.assertTrue(self.journal.exists())
        installed=self.root/'var/lib/cptr-oneclick/installer.json';installed.write_text('{}')
        with self.assertRaises(ValueError):self.run_retire()
        self.assertTrue(self.release.exists());self.assertTrue(self.status.exists())

    def test_interruption_recovers_same_archive_without_replacing_anything(self):
        def fail(stage):
            if stage=='release-archived':raise RuntimeError('interrupted')
        with self.assertRaisesRegex(RuntimeError,'interrupted'):self.run_retire(fault=fail)
        self.assertFalse(self.release.exists());self.assertTrue(self.status.exists());self.assertTrue(self.journal.exists())
        result=self.run_retire();self.assertTrue(result['journal_archive'].exists());self.assertTrue(result['receipt_archive'].exists())
        self.assertEqual((result['release_archive']/'partial').read_bytes(),b'preserve partial')

    def test_changed_legacy_receipt_refused(self):
        self.status.write_text('{"state":"running","pid":4321}')
        with self.assertRaises(ValueError):self.run_retire()
        self.assertTrue(self.release.exists());self.assertTrue(self.journal.exists())

if __name__=='__main__':unittest.main()
