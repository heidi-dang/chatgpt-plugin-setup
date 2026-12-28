#!/usr/bin/env python3
"""Opt-in local source acquisition for unqualified development builds only.

No local bundle creates a production trust anchor. A root-controlled manifest
binds the expected Git commit and exact bundle digest for each component.
"""
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

COMPONENTS = ('backend', 'plugin', 'extension')
FLAG = 'LOCAL_SOURCE_BUNDLES'
DIGEST_KEYS = tuple(name.upper() + '_BUNDLE_SHA256' for name in COMPONENTS)
MAX_MANIFEST = 65536
MAX_BUNDLE = 8 * 1024**3


def bundle_binding(values):
    present = {key for key in (FLAG, *DIGEST_KEYS) if key in values}
    if any(key.endswith('_BUNDLE_SHA256') and key not in DIGEST_KEYS for key in values):
        raise ValueError('Unknown local source bundle component')
    if not present:
        return None
    if (present != {FLAG, *DIGEST_KEYS} or values[FLAG] != 'true'
            or values.get('RELEASE_QUALIFIED') != 'false'):
        raise ValueError('Local source bundles require an explicit unqualified complete manifest')
    for name in COMPONENTS:
        if not re.fullmatch(r'[0-9a-f]{40}', values.get(name.upper() + '_SHA', '')):
            raise ValueError('Invalid local source commit')
        if not re.fullmatch(r'[0-9a-f]{64}', values.get(name.upper() + '_BUNDLE_SHA256', '')):
            raise ValueError('Invalid local source bundle digest')
    return {key: values[key] for key in DIGEST_KEYS}


def trusted_parents(path, expected_uid):
    if not path.is_absolute() or path != Path(os.path.normpath(path)):
        raise ValueError('Local source path must be absolute and normalized')
    for directory in path.parents:
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in {0, expected_uid}:
            raise ValueError('Untrusted local source parent')
        if info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX):
            raise ValueError('Untrusted writable local source parent')


def read_manifest(path, expected_uid):
    path = Path(path)
    trusted_parents(path, expected_uid)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != expected_uid
                or info.st_nlink != 1 or info.st_mode & 0o022 or info.st_size > MAX_MANIFEST):
            raise ValueError('Untrusted local source manifest')
        with os.fdopen(os.dup(fd), 'rb') as stream:
            raw = stream.read(MAX_MANIFEST + 1)
        if len(raw) > MAX_MANIFEST:
            raise ValueError('Local source manifest is oversized')
    finally:
        os.close(fd)
    values = {}
    for line in raw.decode('utf-8').splitlines():
        if not line or line.startswith('#'):
            continue
        key, sep, value = line.partition('=')
        if not sep or key in values or not re.fullmatch(r'[A-Z][A-Z0-9_]*', key):
            raise ValueError('Invalid local source manifest')
        values[key] = value
    if bundle_binding(values) is None:
        raise ValueError('Local source bundles not explicitly enabled')
    return values


def checkout(manifest, component, destination, *, expected_uid=0):
    if component not in COMPONENTS:
        raise ValueError('Invalid local source component')
    manifest = Path(manifest)
    values = read_manifest(manifest, expected_uid)
    bundle = manifest.parent / 'local-source-bundles' / (component + '.bundle')
    trusted_parents(bundle, expected_uid)
    directory = bundle.parent.lstat()
    if directory.st_uid != expected_uid or directory.st_mode & 0o022:
        raise ValueError('Untrusted local source bundle directory')
    fd = os.open(bundle, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != expected_uid
                or info.st_nlink != 1 or info.st_mode & 0o222 or not 0 < info.st_size <= MAX_BUNDLE):
            raise ValueError('Untrusted local source bundle')
        digest = hashlib.sha256()
        count = 0
        while True:
            block = os.read(fd, 1024 * 1024)
            if not block:
                break
            count += len(block)
            if count > info.st_size:
                raise ValueError('Local source bundle changed during read')
            digest.update(block)
        if count != info.st_size or digest.hexdigest() != values[component.upper() + '_BUNDLE_SHA256']:
            raise ValueError('Local source bundle digest mismatch')
        os.lseek(fd, 0, os.SEEK_SET)
        # The verified opened inode, not a re-resolved pathname, is fetched.
        opened = f'/proc/self/fd/{fd}'
        pin = values[component.upper() + '_SHA']
        head = subprocess.run(['/usr/bin/git', 'bundle', 'list-heads', opened, 'HEAD'],
                              pass_fds=(fd,), capture_output=True, text=True, timeout=30, check=True).stdout.strip()
        if head != pin + ' HEAD':
            raise ValueError('Local source bundle commit mismatch')
        destination = Path(destination)
        if os.path.lexists(destination):
            raise ValueError('Local source checkout already exists')
        subprocess.run(['/usr/bin/git', 'init', '-q', str(destination)], check=True, timeout=30)
        subprocess.run(['/usr/bin/git', '-C', str(destination), 'fetch', '--no-tags', opened, 'HEAD'],
                       pass_fds=(fd,), check=True, timeout=300)
        fetched = subprocess.check_output(['/usr/bin/git', '-C', str(destination), 'rev-parse', 'FETCH_HEAD'],
                                          text=True, timeout=30).strip()
        if fetched != pin:
            raise ValueError('Local source fetched commit mismatch')
        after = os.fstat(fd)
        if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError('Local source bundle changed during checkout')
        subprocess.run(['/usr/bin/git', '-C', str(destination), 'checkout', '--detach', 'FETCH_HEAD'],
                       check=True, timeout=300)
        if subprocess.check_output(['/usr/bin/git', '-C', str(destination), 'rev-parse', 'HEAD'],
                                   text=True, timeout=30).strip() != pin:
            raise ValueError('Local source checkout commit mismatch')
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 4 or os.geteuid() == 0:
            raise ValueError('Usage: local-source-bundle.py MANIFEST COMPONENT DESTINATION (unprivileged build only)')
        checkout(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print('Local development source rejected: ' + str(exc), file=sys.stderr)
        raise SystemExit(65)
