#!/usr/bin/env python3
"""Explicitly retire a verified previous-boot, never-installed development attempt.

The normal dispatcher continues to reject legacy running receipts. This
operator-only transition preserves the original receipt, partial tree and root
journal byte-for-byte before a separately bound new development attempt.
"""
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import uuid


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def trusted_dir(path, uid, *, private=False):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o022
            or (private and stat.S_IMODE(info.st_mode) != 0o700)):
        raise ValueError('Untrusted retirement directory: ' + str(path))
    return info


def read_bound(path, uid, digest=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 65536):
            raise ValueError('Untrusted retirement record')
        with os.fdopen(os.dup(fd), 'rb') as stream:
            raw = stream.read(65537)
        if len(raw) > 65536 or (digest and hashlib.sha256(raw).hexdigest() != digest):
            raise ValueError('Retirement record digest mismatch')
        value = json.loads(raw)
        if not isinstance(value, dict): raise ValueError('Invalid retirement record')
        return value, info
    finally:
        os.close(fd)


def publish_noreplace(source, target):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    sync_dir(source.parent)
    if source.parent != target.parent: sync_dir(target.parent)


def create_record(path, value):
    temp = path.parent / ('.intent-' + uuid.uuid4().hex)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(json.dumps(value, sort_keys=True).encode() + b'\n')
            stream.flush(); os.fsync(stream.fileno())
    except BaseException:
        raise
    publish_noreplace(temp, path)


def identity(info):
    return [info.st_dev, info.st_ino, info.st_uid]


def exists(path):
    return os.path.lexists(path)


def directory_once(path, uid):
    if not exists(path):
        path.mkdir(mode=0o700)
        sync_dir(path.parent)
    trusted_dir(path, uid, private=True)


def preboot(info, boot_time):
    if info.st_ctime_ns >= boot_time * 1_000_000_000:
        raise ValueError('Retirement object changed after the current boot')


def retire(*, root, root_uid, previous_boot, journal_digest, receipt_digest,
           current_boot, boot_time, fault=lambda point: None):
    root = Path(root)
    for value in (previous_boot, current_boot):
        if str(uuid.UUID(value)) != value:
            raise ValueError('Invalid boot identity')
    if previous_boot == current_boot or type(boot_time) is not int or boot_time <= 0:
        raise ValueError('A new boot with terminal evidence is required')
    if any(not re.fullmatch('[0-9a-f]{64}', digest) for digest in (journal_digest, receipt_digest)):
        raise ValueError('Invalid previous record digest')
    var = root / 'var/lib'; opt = root / 'opt/cptr'; releases = opt / 'releases'
    for directory in (root / 'var', var, root / 'opt', opt):
        trusted_dir(directory, root_uid)
    trusted_dir(var / 'cptr-oneclick', root_uid, private=True)
    journal = var / '.cptr-development-pipeline.json'
    state_dir = var / ('.cptr-retirement-' + journal_digest[:24])
    intent_path = state_dir / 'intent.json'; old_journal = state_dir / 'pipeline.json'
    if exists(var / 'cptr-oneclick/installer.json'):
        raise ValueError('Installed transaction exists; legacy retirement is not an upgrade')
    for service in ('cptr-backend.service', 'cptr-mcp.service'):
        if exists(root / 'etc/systemd/system' / service):
            raise ValueError('Installed service exists; refuse legacy retirement')
    inputs = dict(previous_boot=previous_boot, current_boot=current_boot,
                  boot_time=boot_time, journal_digest=journal_digest, receipt_digest=receipt_digest)
    if exists(intent_path):
        trusted_dir(state_dir, root_uid, private=True)
        intent, _ = read_bound(intent_path, root_uid)
        if intent.get('inputs') != inputs or intent.get('version') != 1:
            raise ValueError('Retirement attempt binding changed')
    else:
        old, jinfo = read_bound(journal, root_uid, journal_digest)
        preboot(jinfo, boot_time)
        if old.get('version') != 1 or old.get('stage') != 'build-intent':
            raise ValueError('Only a legacy uninstalled build-intent is eligible')
        release_raw = old.get('release', '')
        if not re.fullmatch('/opt/cptr/releases/[A-Za-z0-9_-]+', release_raw):
            raise ValueError('Invalid legacy release path')
        binding = old.get('binding', {})
        builder = binding.get('uid') if isinstance(binding, dict) else None
        if type(builder) is not int or builder < 0 or (root_uid == 0 and builder < 1000):
            raise ValueError('Invalid legacy build account')
        release = releases / Path(release_raw).name
        receipt = releases / (release.name + '.status.json')
        parent = trusted_dir(releases, builder)
        output = trusted_dir(release, builder, private=True)
        value, rinfo = read_bound(receipt, builder, receipt_digest)
        preboot(output, boot_time); preboot(rinfo, boot_time)
        if (value.get('state') != 'running' or type(value.get('pid')) is not int
                or value['pid'] <= 1 or 'supervisor' in value or 'guardian' in value):
            raise ValueError('Not an eligible legacy running receipt')
        if exists(release / 'build-complete') or exists(release / 'build-complete.pending'):
            raise ValueError('A completion marker requires normal recovery')
        if set(p.name for p in releases.iterdir()) != {release.name, receipt.name}:
            raise ValueError('Legacy release parent contains unexpected entries')
        archive = opt / ('.retired-' + release.name + '-' + journal_digest[:24])
        if exists(archive) or exists(old_journal):
            raise ValueError('Unexpected retirement archive already exists')
        intent = dict(version=1, inputs=inputs, release=release.name, builder=builder,
                      parent_identity=identity(parent), release_identity=identity(output),
                      receipt_identity=identity(rinfo), journal_identity=identity(jinfo))
        directory_once(state_dir, root_uid)
        if list(state_dir.iterdir()): raise ValueError('Unexpected retirement journal resources')
        create_record(intent_path, intent)
        fault('intent')
    name, builder = intent['release'], intent['builder']
    if not re.fullmatch('[A-Za-z0-9_-]+', name): raise ValueError('Invalid retirement intent release')
    archive = opt / ('.retired-' + name + '-' + journal_digest[:24])
    result = {'release_archive':archive/name, 'receipt_archive':archive/(name+'.status.json'),
              'journal_archive':old_journal}
    directory_once(archive, root_uid)
    if not set(p.name for p in archive.iterdir()) <= {name, name+'.status.json'}:
        raise ValueError('Unexpected retirement archive content')
    fd = os.open(releases, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        parent = os.fstat(fd)
        named = releases.lstat()
        if (not stat.S_ISDIR(named.st_mode) or
                [parent.st_dev,parent.st_ino] != intent['parent_identity'][:2] or
                (named.st_dev,named.st_ino) != (parent.st_dev,parent.st_ino) or
                parent.st_uid not in (root_uid,builder) or parent.st_mode & 0o022):
            raise ValueError('Retirement release parent identity changed')
        # Revoke the previously delegated parent's write access before moving
        # any resources. The root-controlled parent precludes builder rename
        # races; content of the partial release is archived, never executed.
        if not exists(state_dir/'complete.json') and parent.st_uid != root_uid:
            os.fchown(fd,root_uid,0 if root_uid == 0 else -1)
            os.fsync(fd)
        release = releases/name; receipt = releases/(name+'.status.json')
        if exists(old_journal):
            _old, info = read_bound(old_journal, root_uid, journal_digest)
            if identity(info) != intent['journal_identity']: raise ValueError('Journal identity changed')
            if exists(journal) and not exists(state_dir/'complete.json'):
                raise ValueError('New pipeline appeared before retirement completed')
        else:
            _old, info = read_bound(journal, root_uid, journal_digest)
            if identity(info) != intent['journal_identity']: raise ValueError('Journal identity changed')
        for key, source, dest, expected in [('release',release,result['release_archive'],intent['release_identity']),
                                          ('receipt',receipt,result['receipt_archive'],intent['receipt_identity'])]:
            if exists(dest):
                if exists(source): raise ValueError('Duplicate retirement resource')
                actual = trusted_dir(dest,builder,private=True) if key=='release' else read_bound(dest,builder,receipt_digest)[1]
                if identity(actual)!=expected: raise ValueError('Archived resource identity mismatch')
                continue
            actual = trusted_dir(source,builder,private=True) if key=='release' else read_bound(source,builder,receipt_digest)[1]
            if identity(actual)!=expected: raise ValueError('Retirement resource identity mismatch')
            preboot(actual, boot_time)
            publish_noreplace(source,dest)
            fault(key+'-archived')
        if not exists(state_dir/'complete.json'):
            if os.listdir(fd): raise ValueError('Unexpected release parent content during retirement')
            if os.fstat(fd).st_uid != root_uid:
                os.fchown(fd,root_uid,-1); os.fsync(fd)
            if not exists(old_journal):
                publish_noreplace(journal,old_journal); fault('journal-archived')
            create_record(state_dir/'complete.json', {'version':1,'journal_digest':journal_digest,
                                                        'receipt_digest':receipt_digest})
        else:
            completed,_=read_bound(state_dir/'complete.json',root_uid)
            if completed!={'version':1,'journal_digest':journal_digest,'receipt_digest':receipt_digest}:
                raise ValueError('Invalid retirement completion')
        return result
    finally:
        os.close(fd)


def main(argv):
    if os.geteuid()!=0 or len(argv)!=3:
        raise ValueError('Usage: retire-legacy-development.py PREVIOUS_BOOT_ID JOURNAL_SHA256 RECEIPT_SHA256 (root)')
    base=Path(__file__).resolve().parent
    # The live entrypoint runs only from a root-controlled installer snapshot.
    for path in (base, *base.parents): trusted_dir(path,0)
    trusted_dir(base,0)
    global_lock=runpy.run_path(str(base/'global-installer-lock.py'))
    with global_lock['locked']():
        for unit in ('cptr-backend.service','cptr-mcp.service'):
            state=subprocess.check_output(['/usr/bin/systemctl','show',unit,'-p','LoadState','--value'],text=True,timeout=15).strip()
            if state!='not-found': raise ValueError('Existing CPTR service requires a separate upgrade transaction')
        current=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        boot=int(next(line.split()[1] for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime ')))
        result=retire(root=Path('/'),root_uid=0,previous_boot=argv[0],journal_digest=argv[1],receipt_digest=argv[2],current_boot=current,boot_time=boot)
        print(json.dumps({key:str(value) for key,value in result.items()},sort_keys=True))


if __name__=='__main__':
    try: main(sys.argv[1:])
    except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as error:
        print('Legacy development retirement refused: '+str(error),file=sys.stderr);sys.exit(73)
