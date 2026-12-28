"""Real root-bound local Git bundle checkout through the unprivileged worker.

Run as sudo unshare --net; the build command deliberately stops after source
acquisition. No internet, package install, service action or release activation.
"""
import hashlib
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile

assert os.geteuid() == 0
assert os.readlink('/proc/self/ns/net') != os.readlink('/proc/1/ns/net')
uid = int(os.environ['SUDO_UID'])
account = pwd.getpwuid(uid)
assert uid >= 1000 and account.pw_name != 'cptr'
worker = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory(prefix='cptr-local-source-fixture-') as d:
    root = Path(d)
    root.chmod(0o755)
    repo = root / 'fixture-repo'
    subprocess.run(['/usr/bin/git', 'init', '-q', str(repo)], check=True)
    (repo / 'fixture.txt').write_text('offline pinned source')
    subprocess.run(['/usr/bin/git', '-C', str(repo), 'add', 'fixture.txt'], check=True)
    subprocess.run(['/usr/bin/git', '-C', str(repo), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'fixture'], check=True)
    pin = subprocess.check_output(['/usr/bin/git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
    trusted = root / 'trusted'
    trusted.mkdir(mode=0o755)
    bundles = trusted / 'local-source-bundles'
    bundles.mkdir(mode=0o755)
    fields = ['RELEASE_QUALIFIED=false', 'LOCAL_SOURCE_BUNDLES=true']
    for name in ('backend', 'plugin', 'extension'):
        bundle = bundles / (name + '.bundle')
        subprocess.run(['/usr/bin/git', '-C', str(repo), 'bundle', 'create', str(bundle), 'HEAD'], check=True)
        bundle.chmod(0o444)
        fields += [f'{name.upper()}_SHA={pin}', f'{name.upper()}_BUNDLE_SHA256={hashlib.sha256(bundle.read_bytes()).hexdigest()}']
    manifest = trusted / 'releases.env'
    manifest.write_text('\n'.join(fields) + '\n')
    manifest.chmod(0o644)
    for name in ('build-release-worker.sh', 'local-source-bundle.py'):
        shutil.copyfile(worker.parent / name, trusted / name)
        (trusted / name).chmod(0o555)
    commands = root / 'commands'
    commands.mkdir(mode=0o755)
    for name, script in {'npm':'exit 42', 'uv':'exit 43', 'node':'echo 22'}.items():
        f = commands / name; f.write_text('#!/bin/sh\n' + script + '\n'); f.chmod(0o555)
    user_root = root / 'user'
    user_root.mkdir(mode=0o700)
    os.chown(user_root, uid, account.pw_gid)
    stage = user_root / 'release'
    env = f'PATH={commands}:/usr/bin:/bin'
    args = ['/usr/sbin/runuser', '-u', account.pw_name, '--', '/usr/bin/env', env, '/bin/bash', str(trusted / worker.name), str(stage), str(manifest)]
    result = subprocess.run(args, capture_output=True, text=True, timeout=45)
    assert result.returncode == 42, (result.returncode, result.stdout, result.stderr)
    for name in ('computer', 'plugin', 'extension'):
        path = stage / name
        actual = subprocess.check_output(['/usr/bin/git', '-c', f'safe.directory={path}', '-C', str(path), 'rev-parse', 'HEAD'], text=True).strip()
        assert actual == pin and (path / 'fixture.txt').read_text() == 'offline pinned source'
    assert not (stage / 'build-complete.pending').exists()
    # Change one root-controlled bundle without changing its pinned digest.
    bad = bundles / 'backend.bundle'; bad.chmod(0o644)
    with bad.open('ab') as stream: stream.write(b'corruption')
    bad.chmod(0o444)
    args[-2] = str(user_root / 'rejected')
    rejected = subprocess.run(args, capture_output=True, text=True, timeout=45)
    assert rejected.returncode == 65 and 'digest mismatch' in rejected.stderr, (rejected.returncode, rejected.stderr)
    assert not (user_root / 'rejected' / 'computer').exists()
    print('REAL_OFFLINE_ROOT_BOUND_SOURCE_WORKER=PASS')
