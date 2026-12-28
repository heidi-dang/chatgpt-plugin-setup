#!/usr/bin/env python3
"""Pinned, separately managed CPTR language tools; never modify a sealed release."""
import hashlib
import ctypes
import errno
import io
import json
import os
import pwd
import re
import shutil
from pathlib import Path, PurePosixPath
import runpy
import stat
import subprocess
import sys
import tarfile
import tempfile

BASE=Path(__file__).resolve().parent
ROOT=Path("/opt/cptr-intelligence")
BIN=Path("/usr/local/bin")
NODE=Path("/opt/cptr-toolchain/bin/node")
PYRIGHT={"name":"pyright-1.1.414.tgz","version":"1.1.414",
         "url":"https://registry.npmjs.org/pyright/-/pyright-1.1.414.tgz",
         "sha256":"bf5f473f6167c0d14175492c3263d783b4489a6956e1c06c18e15228e3a3fa42",
         "size":4226827}

def sync_dir(path):
    fd=os.open(path,os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)

def trusted_dir(path,mode):
    st=path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or stat.S_IMODE(st.st_mode)!=mode:
        raise ValueError(f"Untrusted intelligence path: {path}")

def private_stage(parent, prefix):
    # A private parent mode alone does not suppress inherited default ACLs.
    # Strip ACLs only from the fresh, owned staging inode, before extraction.
    stage=Path(tempfile.mkdtemp(prefix=prefix,dir=parent))
    fd=os.open(stage,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd)
        if info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:
            raise ValueError("Unsafe new intelligence stage")
        for name in ("system.posix_acl_default","system.posix_acl_access"):
            try:os.removexattr(fd,name)
            except OSError as exc:
                if exc.errno not in (errno.ENODATA,errno.ENOTSUP):raise
        os.fchmod(fd,0o700)
    finally:os.close(fd)
    return stage

def stage_supervised_build(workspace, source, names, uid, gid):
    # Stage the complete supervisor/guardian pair before delegating the
    # workspace to the operator. The privileged process never executes
    # a builder-writable script.
    for name in ("supervise-build.py","guard-build-group.py",*names):
        path=workspace/name
        shutil.copyfile(source/name,path)
        path.chmod(0o555)
    os.chown(workspace,uid,gid)

def verified_bytes(path,spec):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size!=spec["size"]:
            raise ValueError("Unexpected language package size or type")
        data=f.read(spec["size"]+1)
    if len(data)!=spec["size"] or hashlib.sha256(data).hexdigest()!=spec["sha256"]:
        raise ValueError("Language package digest mismatch")
    return data

def unpack_pyright(data,destination):
    # The archive is already authenticated at the byte level. Reject all
    # non-regular members and paths outside the npm package prefix.
    names=set();total=0
    def ensure_directory(path):
        # pathlib parents=True creates intermediate parents with 0777
        # rather than the requested mode. Set each component explicitly.
        current=destination
        for part in path.relative_to(destination).parts:
            current=current/part
            current.mkdir(exist_ok=True,mode=0o755)
    with tarfile.open(fileobj=io.BytesIO(data),mode="r:gz") as t:
        for m in t:
            path=PurePosixPath(m.name)
            if (path.is_absolute() or not path.parts or path.parts[0]!="package"
                    or any(p in ("..","") for p in path.parts) or str(path) in names
                    or not (m.isdir() or m.isfile()) or len(names)>=10000):
                raise ValueError("Unsafe Pyright archive member")
            names.add(str(path));total+=m.size
            if total>40*1024*1024:raise ValueError("Pyright archive exceeds extraction bound")
            target=destination.joinpath(*path.parts)
            if m.isdir():ensure_directory(target)
            else:
                ensure_directory(target.parent)
                with target.open("xb") as out:
                    out.write(t.extractfile(m).read())
                    os.fchmod(out.fileno(),0o644)
        package=destination/"package"
        meta=json.loads((package/"package.json").read_text())
        if (meta["name"]!="pyright" or meta["version"]!=PYRIGHT["version"]
                or meta["bin"]!={"pyright":"index.js","pyright-langserver":"langserver.index.js"}):
            raise ValueError("Pyright package identity mismatch")
        for name in meta["bin"].values():
            if not (package/name).is_file():raise ValueError("Missing Pyright entrypoint")
    return package

def tree(root):
    result={}
    for p in sorted(root.rglob("*")):
        rel=p.relative_to(root).as_posix()
        if rel=="manifest.json":continue
        st=p.lstat()
        if st.st_uid!=0 or st.st_mode&0o022 or not(stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
            raise ValueError(f"Untrusted intelligence runtime object: {rel} (uid {st.st_uid}, mode {stat.S_IMODE(st.st_mode):04o})")
        if stat.S_ISREG(st.st_mode):
            if st.st_nlink!=1:raise ValueError("Unexpected hardlink in language runtime")
            result[rel]={"mode":stat.S_IMODE(st.st_mode),"sha256":hashlib.sha256(p.read_bytes()).hexdigest()}
    return result

def pyright_root():
    return ROOT/("pyright-"+PYRIGHT["version"]+"-"+PYRIGHT["sha256"][:12])

def expected_wrapper(root,target):
    return f'#!/bin/sh\nexec "{NODE}" "{root}/package/{target}" "$@"\n'.encode()

def record(root):
    return {"version":1,"package":PYRIGHT,"files":tree(root)}

def verify_pyright():
    trusted_dir(ROOT,0o755)
    root=pyright_root();trusted_dir(root,0o755)
    m=root/"manifest.json"
    if m.is_symlink() or m.stat().st_uid!=0 or stat.S_IMODE(m.stat().st_mode)!=0o600:
        raise ValueError("Untrusted Pyright receipt")
    if json.loads(m.read_text())!=record(root):raise ValueError("Pyright runtime changed")
    for name,target in (("pyright","index.js"),("pyright-langserver","langserver.index.js")):
        wrapper=root/name
        if wrapper.read_bytes()!=expected_wrapper(root,target) or stat.S_IMODE(wrapper.stat().st_mode)!=0o755:
            raise ValueError("Pyright launcher changed")
        link=BIN/name
        if not link.is_symlink() or link.lstat().st_uid!=0 or os.readlink(link)!=str(wrapper):
            raise ValueError("Pyright launcher not active")
    return root

def publish_pyright(data):
    trusted_dir(Path("/opt"),0o755); trusted_dir(BIN,0o755)
    if not os.path.lexists(ROOT):ROOT.mkdir(mode=0o755);sync_dir(ROOT.parent)
    trusted_dir(ROOT,0o755)
    root=pyright_root()
    for name in ("pyright","pyright-langserver"):
        link=BIN/name
        if os.path.lexists(link) and (not link.is_symlink() or link.lstat().st_uid!=0 or os.readlink(link)!=str(root/name)):
            raise ValueError("Refusing to overwrite unrelated language executable")
    if not os.path.lexists(root):
        stage=private_stage(ROOT,".pyright-")
        unpack_pyright(data,stage)
        for name,target in (("pyright","index.js"),("pyright-langserver","langserver.index.js")):
            with (stage/name).open("xb") as f:
                f.write(expected_wrapper(root,target));os.fchmod(f.fileno(),0o755)
        with (stage/"manifest.json").open("x") as f:
            json.dump(record(stage),f,sort_keys=True);os.fchmod(f.fileno(),0o600)
        for path in stage.rglob("*"):
            if path.is_dir():path.chmod(0o755)
            else:
                with path.open("rb") as f:os.fsync(f.fileno())
        for path in sorted((p for p in stage.rglob("*") if p.is_dir()),key=lambda p:len(p.parts),reverse=True):
            sync_dir(path)
        stage.chmod(0o755);sync_dir(stage)
        # Parent root-owned; reject a foreign generation, never replace.
        if os.path.lexists(root):raise ValueError("Pyright generation appeared during publication")
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.renameat2(-100,os.fsencode(stage),-100,os.fsencode(root),1):
            raise OSError(ctypes.get_errno(),"Pyright publication refused")
        sync_dir(ROOT)
    else:
        trusted_dir(root,0o755)
        if json.loads((root/"manifest.json").read_text())!=record(root):
            raise ValueError("Existing Pyright generation differs")
    for name in ("pyright","pyright-langserver"):
        link=BIN/name
        if not os.path.lexists(link):
            os.symlink(root/name,link);sync_dir(BIN)
    verify_pyright()
    subprocess.run(["/usr/sbin/runuser","-u","cptr","--",str(BIN/"pyright"),"--version"],check=True,timeout=30)
    print("Pinned Pyright language server installed and verified; no service restart.")

def acquire_pyright():
    trusted_dir(Path("/var/cache"),0o755)
    cache=Path("/var/cache/cptr-intelligence")
    if not os.path.lexists(cache):cache.mkdir(mode=0o700);sync_dir(cache.parent)
    trusted_dir(cache,0o700)
    acquire=runpy.run_path(str(BASE/"artifact-download.py"))["acquire_all"]
    acquire(cache,{"artifacts":[PYRIGHT]},workers=1,timeout=120)
    return verified_bytes(cache/PYRIGHT["sha256"],PYRIGHT)

FDX_SOURCE="72badcd42b6e1bf3932f1f773e512d6c52c1b47e"
FDX_LOCK="fc04189b4eb0deb60bbabca19b61df568cc7383501c46a831013d29ad02b1607"
FDX_RUST="1.101.0"
FDX_FIRST_PATCH="1bb7ea922ddeafef8fbcabdd4935707346eb7207568694b267aab218872a00fd"
FDX_SECOND_PATCH="66e60969a316b7d2c1ea4ce21a893ce002f25f282b1474f3f9328bff29266e53"
FDX_PREVIOUS_PATCH="cb2fa9e8f3670f1579597dfc681bfb334bf467a9e95506175112df74239c84e7"
FDX_FIRST_TREE="1cacc5160f4b20e0ad6e07eeec8961c995506b76"
FDX_SECOND_TREE="596be276e850cd09fc7f9ddb0bdf6b7ebf05e5b7"
FDX_PREVIOUS_TREE="44e7b58d9aac19d36be47b166b76207f88a27bf5"
FDX_FOURTH_PATCH="0c6426635970e165021cc135f2fd825e24b38c5445c65397d71a93e01237e8e2"
FDX_FOURTH_TREE="c5beb09e5dd1eea1f85090cd3a308c41e1ed1f0e"
FDX_PATCH="d33c1d6469c644ef47b9eb691395a76b15fec0469f3889ebdb63e52a608091d6"
FDX_TREE="bb33d047846ec5c856a1174a00e5e5b707b246c0"


def fdx_receipt(value,allow_legacy=False):
    fields={"source","cargo_lock","rust","sha256","size"}
    legacy=isinstance(value,dict) and set(value)==fields
    permitted={(FDX_PATCH,FDX_TREE)}
    if allow_legacy:permitted.update(((FDX_PREVIOUS_PATCH,FDX_PREVIOUS_TREE),(FDX_FIRST_PATCH,FDX_FIRST_TREE),(FDX_SECOND_PATCH,FDX_SECOND_TREE),(FDX_FOURTH_PATCH,FDX_FOURTH_TREE)))
    patched=(isinstance(value,dict) and set(value)==fields|{"patch","source_tree"}
             and (value["patch"],value["source_tree"]) in permitted)
    if (not (patched or (legacy and allow_legacy))
            or value["source"]!=FDX_SOURCE or value["cargo_lock"]!=FDX_LOCK or value["rust"]!=FDX_RUST
            or not isinstance(value["sha256"],str) or not re.fullmatch(r"[0-9a-f]{64}",value["sha256"])
            or type(value["size"]) is not int or not 0<value["size"]<=64*1024*1024):
        raise ValueError("Invalid pinned FDX build provenance")
    return value


def probe_fdx(binary,require_graph=True,require_paging=True):
    account=pwd.getpwnam("cptr")
    with tempfile.TemporaryDirectory(prefix="cptr-fdx-verify-",dir="/var/tmp") as tmp:
        root=Path(tmp);os.chown(root,account.pw_uid,account.pw_gid)
        argv=["/usr/sbin/runuser","-u","cptr","--","/usr/bin/env","HOME="+tmp,
              "PATH=/usr/local/bin:/usr/bin:/bin"]
        subprocess.run([*argv,"git","-C",tmp,"init","-q"],check=True,timeout=15)
        (root/"sample.py").write_text("def sample():\n    return 42\n")
        out=subprocess.check_output([*argv,str(binary),"capabilities","--contract-version","1","--format","json"],timeout=20)
        cap=json.loads(out);assert cap["fdx_protocol_version"]==2 and cap["capability_contract_version"]==1
        request={"id":"cptr-qualification","op":"negotiate","args":{"protocol":2,"capabilities":["read","search","outline"]}}
        response=subprocess.check_output([*argv,str(binary),"serve","--root",tmp],
                     input=(json.dumps(request)+"\n").encode(),timeout=20)
        value=json.loads(response.splitlines()[0])
        if (value.get("id")!=request["id"] or value.get("ok") is not True or
                value.get("value",{}).get("protocol")!=2 or
                not {"read","search","outline"}<=set(value["value"]["selected_capabilities"])):
            raise ValueError("FDX daemon protocol qualification failed")
        if require_graph:
            for i in range(40):
                (root/f"consumer_{i}.py").write_text("from sample import sample\n")
            out=subprocess.check_output([*argv,str(binary),"impact",str(root/"sample.py"),
                "--root",tmp,"--direction","in","--format","json"],timeout=20)
            edges=json.loads(out)[0]["inbound"]
            if {Path(e["path"]).name for e in edges}!={f"consumer_{i}.py" for i in range(40)}:
                raise ValueError("FDX dependency recall qualification failed")
        if require_paging:
            for i in range(40,125):
                (root/f"consumer_{i}.py").write_text("from sample import sample\n")
            req={"id":"scale","op":"impact","args":{"paths":["sample.py"],"direction":"in","depth":1,"compact":True}}
            raw=subprocess.check_output([*argv,str(binary),"serve","--root",tmp],input=(json.dumps(req)+"\n").encode(),timeout=20)
            page=json.loads(raw.splitlines()[0])
            assert page["ok"] and page["value"]["pagination"]["total"]==125
            assert page["value"]["pagination"]["has_more"] is False
            assert len(page["value"]["targets"][0]["inbound_paths"])==125




def verify_fdx_generation(root,allow_legacy=False):
    if root.parent!=ROOT:raise ValueError("Unexpected FDX runtime root")
    trusted_dir(root,0o755)
    target=root/"fdx"
    manifest=root/"manifest.json"
    if manifest.is_symlink() or manifest.stat().st_uid!=0 or stat.S_IMODE(manifest.stat().st_mode)!=0o600:
        raise ValueError("Untrusted FDX receipt")
    pin=fdx_receipt(load_small_json(manifest,0),allow_legacy)
    if root.name!="fdx-"+FDX_SOURCE[:12]+"-"+pin["sha256"][:12]:
        raise ValueError("FDX runtime generation path mismatch")
    st=target.lstat()
    if st.st_uid!=0 or stat.S_IMODE(st.st_mode)!=0o755 or st.st_nlink!=1:
        raise ValueError("Untrusted FDX binary")
    verified_bytes(target,pin)
    probe_fdx(target,require_graph="patch" in pin,require_paging=pin.get("patch")==FDX_PATCH)
    return pin

def verify_fdx(allow_legacy=False):
    trusted_dir(ROOT,0o755);trusted_dir(BIN,0o755)
    link=BIN/"fdx"
    if not link.is_symlink() or link.lstat().st_uid!=0:
        raise ValueError("FDX launcher not managed")
    target=Path(os.readlink(link));root=target.parent
    if target.name!="fdx":raise ValueError("Unexpected FDX launcher target")
    verify_fdx_generation(root,allow_legacy)
    return root

def replace_fdx_link(link,target):
    with tempfile.TemporaryDirectory(prefix=".cptr-fdx-link-",dir=BIN) as temp:
        staged=Path(temp)/"fdx"
        os.symlink(target,staged)
        os.replace(staged,link);sync_dir(BIN)

def publish_fdx(binary,pin):
    pin=fdx_receipt(pin);data=verified_bytes(binary,pin)
    trusted_dir(Path("/opt"),0o755);trusted_dir(BIN,0o755)
    if not os.path.lexists(ROOT):ROOT.mkdir(mode=0o755);sync_dir(ROOT.parent)
    trusted_dir(ROOT,0o755)
    root=ROOT/("fdx-"+FDX_SOURCE[:12]+"-"+pin["sha256"][:12])
    link=BIN/"fdx"
    old_target=None
    if os.path.lexists(link):
        previous=verify_fdx(allow_legacy=True)
        old_target=previous/"fdx"
    if not os.path.lexists(root):
        stage=private_stage(ROOT,".fdx-")
        with (stage/"fdx").open("xb") as f:
            f.write(data);os.fchmod(f.fileno(),0o755);f.flush();os.fsync(f.fileno())
        with (stage/"manifest.json").open("x") as f:
            json.dump(pin,f,sort_keys=True);os.fchmod(f.fileno(),0o600);f.flush();os.fsync(f.fileno())
        stage.chmod(0o755);sync_dir(stage)
        probe_fdx(stage/"fdx")
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.renameat2(-100,os.fsencode(stage),-100,os.fsencode(root),1):
            raise OSError(ctypes.get_errno(),"FDX publication refused")
        sync_dir(ROOT)
    else:
        trusted_dir(root,0o755)
        if fdx_receipt(json.loads((root/"manifest.json").read_text()))!=pin:
            raise ValueError("Existing FDX generation differs")
        verified_bytes(root/"fdx",pin)
    if old_target!=root/"fdx":
        verify_fdx_generation(root)
        if old_target is not None and os.readlink(link)!=str(old_target):
            raise ValueError("FDX launcher changed during migration")
        if old_target is None and os.path.lexists(link):
            raise ValueError("FDX launcher appeared during migration")
        replace_fdx_link(link,root/"fdx")
        try:verify_fdx()
        except Exception:
            if old_target is not None:replace_fdx_link(link,old_target)
            else:link.unlink();sync_dir(BIN)
            raise
    else:verify_fdx()
    print("Native FDX protocol 2 installed and verified; no service restart.")


def load_small_json(path,uid=None):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>16384
                or (uid is not None and st.st_uid!=uid)):
            raise ValueError("Untrusted FDX build receipt")
        return json.loads(f.read(16385))


def ensure_fdx():
    if os.path.lexists(BIN/"fdx"):
        active=verify_fdx(allow_legacy=True)
        if load_small_json(active/"manifest.json",0).get("patch")==FDX_PATCH:
            return
    if os.path.lexists(ROOT):
        trusted_dir(ROOT,0o755)
        generations=[]
        for candidate in ROOT.glob("fdx-"+FDX_SOURCE[:12]+"-*"):
            trusted_dir(candidate,0o755)
            pin=fdx_receipt(load_small_json(candidate/"manifest.json",0),True)
            if pin.get("patch")==FDX_PATCH:generations.append((candidate,pin))
        if len(generations)>1:raise ValueError("Ambiguous retained patched FDX generations")
        if generations:
            root,pin=generations[0];publish_fdx(root/"fdx",pin)
            return
    raw=os.environ.get("SUDO_UID","")
    if not raw.isdecimal() or int(raw)<1000:
        raise ValueError("Missing authorized non-root FDX build account; invoke OneClick with sudo as operator")
    account=pwd.getpwuid(int(raw))
    if account.pw_name in ("root","cptr"):raise ValueError("Unsafe FDX build account")
    workspace=private_stage("/var/tmp","cptr-fdx-builder-")
    stage_supervised_build(workspace,BASE,("build-fdx-runtime.sh","fdx-dependency-resolution.patch"),
                           account.pw_uid,account.pw_gid)
    try:
        subprocess.run(["/usr/sbin/runuser","-u",account.pw_name,"--","/usr/bin/env","-i",
                        "HOME="+str(workspace),"PATH=/usr/bin:/bin",
                        "/bin/bash","-c",
                        'exec /usr/bin/python3 -IB "$1/supervise-build.py" --wrapper-pid "$PPID" "$1/build.status.json" 1800 /bin/bash "$1/build-fdx-runtime.sh" "$1"',
                        "cptr-fdx-build",str(workspace)],check=True,timeout=1850)
        status=load_small_json(workspace/"build.status.json",account.pw_uid)
        if status.get("state")!="finished" or status.get("exit_code")!=0:
            raise ValueError("FDX build lacks a successful terminal supervision receipt")
        pin=fdx_receipt(load_small_json(workspace/"provenance.json",account.pw_uid))
        publish_fdx(workspace/"target/release/fdx",pin)
    finally:
        print(f"FDX build evidence retained: {workspace}")


def provider_runtime(action):
    subprocess.run(["/usr/bin/python3","-I",str(BASE/"intelligence-providers-runtime.py"),action],check=True,timeout=1200)

def ensure_all():
    if os.path.lexists(BIN/"pyright") and os.path.lexists(BIN/"pyright-langserver"):
        verify_pyright()
    else:
        publish_pyright(acquire_pyright())
    ensure_fdx()
    provider_runtime("ensure")


def main(args):
    if os.geteuid()!=0 or not args:raise ValueError("Privileged local intelligence operation required")
    os.umask(0o022)
    with runpy.run_path(str(BASE/"global-installer-lock.py"))["locked"]():
        if args==["ensure-all"]:ensure_all();return
        if args==["verify-all"]:verify_pyright();verify_fdx();provider_runtime("verify");print("FDX, Pyright and semantic providers verified");return
        if args==["verify-pyright"]:verify_pyright();print("Pyright verified");return
        if args==["install-pyright"]:publish_pyright(acquire_pyright());return
        if len(args)==2 and args[0]=="install-pyright":
            publish_pyright(verified_bytes(Path(args[1]),PYRIGHT));return
        if args==["verify-fdx"]:verify_fdx();print("FDX verified");return
        if len(args)==3 and args[0]=="install-fdx":
            publish_fdx(Path(args[1]),load_small_json(Path(args[2])));return
        raise ValueError("Unknown intelligence operation")

if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as e:print(f"Intelligence tools: {e}",file=sys.stderr);sys.exit(65)
