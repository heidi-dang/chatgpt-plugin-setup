#!/usr/bin/env python3
"""Publish isolated, pinned language providers without altering the sealed CPTR release."""
import os, sys, stat, hashlib, json, shutil, tempfile, subprocess, pathlib, pwd, runpy
ROOT=pathlib.Path('/opt/cptr-intelligence')
BIN=pathlib.Path('/usr/local/bin')
NODE='/opt/cptr-toolchain/bin/node'
LOCK='05724dc484aa77f94e124fd66b2e122c4556311889abe7ce3072a36671e45461'
ANALYZER='eb43443b5f147fef5e9cf4ce98e3f79ae6ae0b50d5d185ac0077aad07b02bf91'
GEN=ROOT/('providers-ts6-rust1.101-'+LOCK[:12])
def private_stage(parent,prefix):
    # Reuse the root-owned intelligence staging boundary for provider trees.
    helper=pathlib.Path(__file__).resolve().with_name("language-tools-runtime.py")
    return runpy.run_path(str(helper))["private_stage"](parent,prefix)
def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()
def trusted_dir(p):
    s=p.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid!=0 or stat.S_IMODE(s.st_mode)!=0o755:
        raise ValueError('Untrusted provider directory: '+str(p))
def fsync(p):
    fd=os.open(p,os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)
def manifest(root):
    records={}
    for p in sorted(root.rglob('*')):
        rel=p.relative_to(root).as_posix()
        if rel=='manifest.json':continue
        st=p.lstat()
        if st.st_uid!=0 or st.st_mode&0o022 and not stat.S_ISLNK(st.st_mode):raise ValueError('Untrusted provider member: '+rel)
        if stat.S_ISLNK(st.st_mode):
            target=os.readlink(p)
            if os.path.isabs(target) or not p.resolve(strict=True).is_relative_to(root):raise ValueError('Unsafe provider link: '+rel)
            records[rel]=['link',target]
        elif stat.S_ISREG(st.st_mode):records[rel]=['file',st.st_size,digest(p),stat.S_IMODE(st.st_mode)]
        elif stat.S_ISDIR(st.st_mode):records[rel]=['dir',stat.S_IMODE(st.st_mode)]
        else:raise ValueError('Invalid provider member: '+rel)
    return records
def launcher_text(name):
    if name=='typescript-language-server':
        return '#!/bin/sh\nexec '+NODE+' '+str(GEN/'node_modules/typescript-language-server/lib/cli.mjs')+' "$@"\n'
    if name=='scip-typescript':
        return '#!/bin/sh\nexec '+NODE+' '+str(GEN/'node_modules/@sourcegraph/scip-typescript/dist/src/main.js')+' "$@"\n'
    if name=='rust-analyzer':
        return '#!/bin/sh\nexport PATH="'+str(GEN/'rust/bin')+':$PATH"\nexport RUST_SRC_PATH="'+str(GEN/'rust/lib/rustlib/src/rust/library')+'"\nexec "'+str(GEN/'rust/bin/rust-analyzer')+'" "$@"\n'
    if name=='tsc':
        return '#!/bin/sh\nexec '+NODE+' '+str(GEN/'node_modules/typescript/bin/tsc')+' "$@"\n'
    if name in ('cargo','rustc'):
        return '#!/bin/sh\nexport PATH="'+str(GEN/'rust/bin')+':$PATH"\nexec "'+str(GEN/'rust/bin'/name)+'" "$@"\n'
    raise ValueError(name)
NAMES=('typescript-language-server','scip-typescript','rust-analyzer','tsc','cargo','rustc')
COMPILERS={'tsc','cargo','rustc'}

def validate(root):
    if digest(root/'package-lock.json')!=LOCK or digest(root/'rust/bin/rust-analyzer')!=ANALYZER:
        raise ValueError('Provider provenance mismatch')
    for name,version in [('typescript','6.0.3'),('typescript-language-server','6.1.0'),('@sourcegraph/scip-typescript','0.6.2')]:
        if json.loads((root/'node_modules'/name/'package.json').read_text())['version']!=version:raise ValueError('Provider version mismatch')
def verify_runtime():
    trusted_dir(ROOT);trusted_dir(BIN);trusted_dir(GEN)
    validate(GEN)
    m=GEN/'manifest.json';st=m.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or stat.S_IMODE(st.st_mode)!=0o600:raise ValueError('Untrusted manifest')
    if json.loads(m.read_text())!=manifest(GEN):raise ValueError('Provider tree mismatch')

def existing_system_compiler(name):
    if name not in COMPILERS:return None
    found=shutil.which(name,path="/usr/bin:/bin")
    if not found:return None
    actual=pathlib.Path(found).resolve(strict=True);st=actual.stat()
    if st.st_uid!=0 or st.st_mode&0o022 or not stat.S_ISREG(st.st_mode):raise ValueError("Untrusted existing compiler "+name)
    return found

def verify_launchers(probe=True):
    for name in NAMES:
        p=BIN/name
        if not os.path.lexists(p):
            existing=existing_system_compiler(name)
            if existing:p=pathlib.Path(existing)
            else:raise ValueError("Missing managed launcher "+name)
        else:
            st=p.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or stat.S_IMODE(st.st_mode)!=0o755 or p.read_text()!=launcher_text(name):raise ValueError('Untrusted launcher '+name)
        if probe:
            out=subprocess.check_output(['/usr/sbin/runuser','-u','cptr','--',str(p),'--version'],timeout=20,text=True,stderr=subprocess.STDOUT)
            print(name,out.strip())
    print('CPTR language provider runtime verified')

def verify(probe=True):
    verify_runtime()
    verify_launchers(probe)

def ensure_launchers():
    for name in NAMES:
        p=BIN/name
        if os.path.lexists(p):
            st=p.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or p.read_text()!=launcher_text(name):raise ValueError('Refusing unrelated executable: '+str(p))
    for name in NAMES:
        p=BIN/name
        if not os.path.lexists(p) and not existing_system_compiler(name):
            fd,temp=tempfile.mkstemp(prefix='.cptr-provider-',dir=BIN)
            with os.fdopen(fd,'w') as f:f.write(launcher_text(name));os.fchmod(f.fileno(),0o755);f.flush();os.fsync(f.fileno())
            os.link(temp,p);os.unlink(temp);fsync(BIN)

def install(npm,rust):
    trusted_dir(ROOT);trusted_dir(BIN)
    if not os.path.lexists(GEN):
        if digest(npm/'package-lock.json')!=LOCK or digest(rust/'bin/rust-analyzer')!=ANALYZER:raise ValueError('Unexpected source pin')
        stage=private_stage(ROOT,'.providers-')
        # No source symlinks are followed; root stage is inaccessible until verified.
        shutil.copytree(npm/'node_modules',stage/'node_modules',symlinks=True)
        shutil.copyfile(npm/'package-lock.json',stage/'package-lock.json')
        shutil.copytree(rust,stage/'rust',symlinks=True)
        for p in stage.rglob('*'):
            st=p.lstat()
            if stat.S_ISLNK(st.st_mode):continue
            if stat.S_ISDIR(st.st_mode):p.chmod(0o755)
            elif stat.S_ISREG(st.st_mode):p.chmod(0o755 if st.st_mode&0o111 else 0o644)
            else:raise ValueError('Invalid runtime file')
        validate(stage)
        with (stage/'manifest.json').open('x') as f:
            json.dump(manifest(stage),f,sort_keys=True);os.fchmod(f.fileno(),0o600);f.flush();os.fsync(f.fileno())
        stage.chmod(0o755);fsync(stage)
        os.rename(stage,GEN);fsync(ROOT)
    else:
        trusted_dir(GEN);validate(GEN)
        if json.loads((GEN/'manifest.json').read_text())!=manifest(GEN):raise ValueError('Existing runtime differs')
    verify_runtime()
    ensure_launchers()
    verify_launchers()
def ensure():
    if os.path.lexists(GEN):
        verify_runtime()
        ensure_launchers()
        verify_launchers()
        return
    uid=os.environ.get("SUDO_UID","")
    if not uid.isdecimal() or int(uid)<1000:raise ValueError("Authorized non-root provider build account required")
    account=pwd.getpwuid(int(uid))
    if account.pw_name in ("root","cptr"):raise ValueError("Unsafe provider build account")
    base=private_stage("/var/tmp","cptr-provider-builder-")
    source=pathlib.Path(__file__).resolve().parent
    stage=runpy.run_path(str(source/"language-tools-runtime.py"))["stage_supervised_build"]
    stage(base,source,("build-language-providers.sh","intelligence-providers-package.json",
                       "intelligence-providers-lock.json"),account.pw_uid,account.pw_gid)
    try:
        subprocess.run(["/usr/sbin/runuser","-u",account.pw_name,"--","/usr/bin/env","-i","HOME="+str(base),"PATH=/usr/bin:/bin",
            "/bin/bash","-c",'exec /usr/bin/python3 -IB "$1/supervise-build.py" --wrapper-pid "$PPID" "$1/build.status.json" 900 /bin/bash "$1/build-language-providers.sh" "$1"',
            "cptr-provider-build",str(base)],check=True,timeout=950)
        st=base/"build.status.json"
        if st.is_symlink() or st.stat().st_uid!=account.pw_uid or st.stat().st_size>16384:raise ValueError("Untrusted provider build status")
        status=json.loads(st.read_text())
        if status.get("state")!="finished" or status.get("exit_code")!=0:raise ValueError("Unverified provider build")
        install(base/"npm",base/"rustup-home/toolchains/1.101.0-x86_64-unknown-linux-gnu")
    finally:
        print("Provider build evidence retained:",base)

if __name__=='__main__':
    if os.geteuid()!=0:raise SystemExit('root-managed operation required')
    if sys.argv[1:]==['verify']:verify()
    elif sys.argv[1:]==['ensure']:ensure()
    elif len(sys.argv)==4 and sys.argv[1]=='install':install(pathlib.Path(sys.argv[2]),pathlib.Path(sys.argv[3]))
    else:raise SystemExit('Usage: install NPM_ROOT RUST_TOOLCHAIN | verify')
