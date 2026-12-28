"""A local development bundle is explicit, immutable and exact-commit bound."""
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1] / 'oneclick'


class LocalSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.root.chmod(0o700)
        self.repo = self.root / 'repository'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        (self.repo / 'data.txt').write_text('version one')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'data.txt'], check=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'fixture'], check=True)
        self.pin = subprocess.check_output(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], text=True).strip()
        self.manifest = self.root / 'releases.env'
        self.bundles = self.root / 'local-source-bundles'
        self.bundles.mkdir(mode=0o700)
        for name in ('backend', 'plugin', 'extension'):
            bundle = self.bundles / (name + '.bundle')
            subprocess.run(['git', '-C', str(self.repo), 'bundle', 'create', str(bundle), 'HEAD'], check=True)
            bundle.chmod(0o400)
        self.write_manifest()

    def write_manifest(self, extra='', *, partial=False, qualified='false'):
        fields = [f'RELEASE_QUALIFIED={qualified}', 'LOCAL_SOURCE_BUNDLES=true']
        for name in ('backend', 'plugin', 'extension'):
            fields.append(f'{name.upper()}_SHA={self.pin}')
            if not (partial and name == 'extension'):
                value = hashlib.sha256((self.bundles / (name + '.bundle')).read_bytes()).hexdigest()
                fields.append(f'{name.upper()}_BUNDLE_SHA256={value}')
        self.manifest.write_text('\n'.join(fields) + '\n' + extra)
        self.manifest.chmod(0o600)

    def module(self):
        spec = importlib.util.spec_from_file_location('local_source_bundle', BASE / 'local-source-bundle.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_authenticated_bundle_checkout_uses_exact_commit(self):
        module = self.module()
        target = self.root / 'checkout'
        module.checkout(self.manifest, 'backend', target, expected_uid=os.getuid())
        self.assertEqual(subprocess.check_output(['git', '-C', str(target), 'rev-parse', 'HEAD'], text=True).strip(), self.pin)
        self.assertEqual((target / 'data.txt').read_text(), 'version one')

    def test_reject_tampered_writable_or_symlink_bundle(self):
        module = self.module()
        bundle = self.bundles / 'backend.bundle'
        bundle.chmod(0o600)
        with self.assertRaisesRegex(ValueError, 'Untrusted'):
            module.checkout(self.manifest, 'backend', self.root / 'writable', expected_uid=os.getuid())
        self.assertFalse((self.root / 'writable').exists())
        with bundle.open('ab') as stream:
            stream.write(b'changed')
        bundle.chmod(0o400)
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            module.checkout(self.manifest, 'backend', self.root / 'tampered', expected_uid=os.getuid())
        self.assertFalse((self.root / 'tampered').exists())
        bundle.rename(self.bundles / 'other.bundle')
        bundle.symlink_to('other.bundle')
        with self.assertRaises((OSError, ValueError)):
            module.checkout(self.manifest, 'backend', self.root / 'symlink', expected_uid=os.getuid())
        self.assertFalse((self.root / 'symlink').exists())

    def test_bundle_digests_bind_pipeline_recovery_and_do_not_affect_legacy(self):
        module = self.module()
        self.assertIsNone(module.bundle_binding({'RELEASE_QUALIFIED': 'false'}))
        values = module.read_manifest(self.manifest, os.getuid())
        binding = module.bundle_binding(values)
        self.assertEqual(set(binding), set(module.DIGEST_KEYS))
        dispatcher_spec = importlib.util.spec_from_file_location(
            'development_dispatcher', BASE / 'development-dispatcher.py')
        dispatcher = importlib.util.module_from_spec(dispatcher_spec)
        dispatcher_spec.loader.exec_module(dispatcher)
        (self.root / 'var/lib').mkdir(parents=True, mode=0o700)
        (self.root / 'var').chmod(0o700)
        identity = {'uid': os.getuid(), 'source_bundles': binding}
        kwargs = dict(root=self.root, root_uid=os.getuid())
        args = ('/opt/cptr/releases/test', '22.24.0', 'a'*64, 'b'*64)
        dispatcher.save_progress(args[0], 'bootstrap-intent', *args[1:],
                                 binding=identity, **kwargs)
        changed = dict(binding, BACKEND_BUNDLE_SHA256='c'*64)
        with self.assertRaisesRegex(dispatcher.DispatchError, 'binding|tuple'):
            dispatcher.save_progress(args[0], 'bootstrap-complete', *args[1:],
                                     binding={'uid': os.getuid(), 'source_bundles': changed},
                                     **kwargs)
        dispatcher.save_progress(args[0], 'bootstrap-complete', *args[1:],
                                 binding=identity, **kwargs)

    def test_reject_partial_production_and_mismatched_commit(self):
        module = self.module()
        self.write_manifest(partial=True)
        with self.assertRaises(ValueError):
            module.checkout(self.manifest, 'backend', self.root / 'partial', expected_uid=os.getuid())
        self.write_manifest(qualified='true')
        with self.assertRaises(ValueError):
            module.checkout(self.manifest, 'backend', self.root / 'production', expected_uid=os.getuid())
        self.write_manifest()
        self.manifest.write_text(self.manifest.read_text().replace(f'BACKEND_SHA={self.pin}', 'BACKEND_SHA=' + 'a'*40))
        with self.assertRaisesRegex(ValueError, 'commit mismatch'):
            module.checkout(self.manifest, 'backend', self.root / 'wrong-pin', expected_uid=os.getuid())


if __name__ == '__main__':
    unittest.main()
