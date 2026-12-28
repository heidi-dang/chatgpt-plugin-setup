#!/usr/bin/env python3
"""Atomic, recoverable toolchain transition for a never-installed development host.

Both complete root-controlled trees are independently verified. The old tree
is retained; no in-place overwrite, deletion, symlink switch or live service
upgrade is permitted.
"""
import ctypes
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys

BASE=Path(__file__).resolve().parent
PROV=runpy.run_path(str(BASE/'toolchain-provenance.py'))


def trusted(path,uid):
    st=path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=uid or st.st_mode & 0o022:
        raise ValueError('Untrusted toolchain rotation directory')


def validate_digests(values):
    if len(values)!=2 or any(not re.fullmatch('[a-f0-9]{64}',x) for x in values):
        raise ValueError('Invalid toolchain digest binding')


def rotate(opt,old,new,*,uid=0,fault=lambda point:None):
    validate_digests(old);validate_digests(new)
    if old==new:raise ValueError('Toolchain identity has not changed')
    opt=Path(opt);trusted(opt,uid)
    live=opt/'cptr-toolchain'
    candidate=opt/('cptr-toolchain-candidate-'+new[0][:16]+'-'+new[1][:16])
    archive=opt/('.cptr-toolchain-retired-'+old[0][:16]+'-'+old[1][:16])
    verify=PROV['verify'];sync=PROV['sync_dir']
    trusted(live,uid)
    if os.path.lexists(archive):
        if os.path.lexists(candidate):raise ValueError('Ambiguous toolchain retirement resources')
        trusted(archive,uid);verify(live,list(new),uid);verify(archive,list(old),uid)
        return archive
    trusted(candidate,uid)
    try:
        verify(live,list(old),uid)
    except (OSError,ValueError):
        # An interruption after the atomic exchange has a unique profile:
        # the live tree is new, the candidate path contains the verified old tree.
        verify(live,list(new),uid);verify(candidate,list(old),uid)
    else:
        verify(candidate,list(new),uid)
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.renameat2(-100,os.fsencode(live),-100,os.fsencode(candidate),2):
            error=ctypes.get_errno();raise OSError(error,os.strerror(error))
        sync(opt);fault('exchanged')
        verify(live,list(new),uid);verify(candidate,list(old),uid)
    PROV['publish_noreplace'](candidate,archive)
    fault('archived')
    verify(live,list(new),uid);verify(archive,list(old),uid)
    return archive


def active_binary_users():
    prefix='/opt/cptr-toolchain/'
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():continue
        for label in ('exe','cwd'):
            try:target=os.readlink(entry/label)
            except (FileNotFoundError,ProcessLookupError,PermissionError):continue
            if target.startswith(prefix):raise ValueError('Toolchain in current process use (PID '+entry.name+')')


def main(args):
    if os.geteuid()!=0 or len(args)!=4:raise ValueError('Usage: rotate-development-toolchain.py OLD_NODE OLD_UV NEW_NODE NEW_UV (root)')
    for path in (BASE,*BASE.parents):trusted(path,0)
    lock=runpy.run_path(str(BASE/'global-installer-lock.py'))
    with lock['locked']():
        if os.path.lexists('/var/lib/.cptr-development-pipeline.json') or os.path.lexists('/var/lib/cptr-oneclick/installer.json'):
            raise ValueError('An active pipeline or installed transaction exists')
        for unit in ('cptr-backend.service','cptr-mcp.service'):
            if subprocess.check_output(['/usr/bin/systemctl','show',unit,'-p','LoadState','--value'],text=True,timeout=15).strip()!='not-found':
                raise ValueError('Installed services require a separate upgrade transaction')
        active_binary_users()
        fd=PROV['lock'](Path('/opt/.cptr-toolchain.lock'),0)
        try:print(rotate(Path('/opt'),tuple(args[:2]),tuple(args[2:])))
        finally:os.close(fd)
if __name__=='__main__':
    try:main(sys.argv[1:])
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
        print('Development toolchain transition refused: '+str(exc),file=sys.stderr);sys.exit(73)
