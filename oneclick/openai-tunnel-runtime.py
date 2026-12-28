#!/usr/bin/env python3
"""Manage a separate, outbound-only OpenAI Secure MCP Tunnel for CPTR.

No secrets in arguments, sealed release or logs. The existing simple-mcp
identity and service are never reused; start and boot enablement are explicit.
"""
import ctypes
import getpass
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import shlex
import runpy
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request

BASE = Path(__file__).resolve().parent
STATE = Path("/var/lib/cptr-oneclick")
CONFIG = Path("/etc/cptr/tunnel")
RUNTIME = Path("/opt/cptr/tunnel-runtime")
UNIT = Path("/etc/systemd/system/cptr-tunnel.service")
PROTECTED_PORTS = {8080, 8765, 49374}
ARCHIVES = {
    "x86_64": "efec9415c4a565f569d93cb535782428bf53d0ec9566afbb80a352e8525c192f",
    "aarch64": "eb2613d8d6dbcfdb6ed1babf9e7cedb031a4294e9ebddeead74b59621a06787a",
}
UNIT_NAME = "cptr-tunnel.service"


def trusted_dir(path, mode=None, uid=0):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o022
            or (mode is not None and stat.S_IMODE(info.st_mode) != mode)):
        raise ValueError("Untrusted tunnel directory")


def read_file(path, *, uid=0, mode=None, limit=1024*1024):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or (uid is not None and info.st_uid != uid)
                or (mode is not None and stat.S_IMODE(info.st_mode) != mode)
                or info.st_size > limit):
            raise ValueError("Untrusted tunnel resource")
        with os.fdopen(os.dup(fd), "rb") as stream:
            data = stream.read(limit+1)
        if len(data)>limit:
            raise ValueError("Oversized tunnel resource")
        return data
    finally:
        os.close(fd)


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def ensure_file(path, data, mode, *, uid=0):
    path = Path(path)
    if os.path.lexists(path):
        if read_file(path, uid=uid, mode=mode, limit=max(len(data), 1)) != data:
            raise ValueError("Refuse to replace existing tunnel resource")
        return
    fd, temporary = tempfile.mkstemp(prefix=".tunnel-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renameat2(-100, os.fsencode(temporary), -100, os.fsencode(path), 1):
            raise OSError(ctypes.get_errno(), "Tunnel publication refused")
        sync_dir(path.parent)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


def ensure_dir(path, mode, *, uid=0, recover_private=False):
    created = False
    if not os.path.lexists(path):
        path.mkdir(mode=0o700)
        created = True
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd)
        actual=stat.S_IMODE(info.st_mode)
        if info.st_uid!=uid:raise ValueError("Untrusted tunnel directory")
        if actual!=mode:
            if not (mode==0o755 and actual==0o700 and (created or recover_private)
                    and not os.listdir(fd)):
                raise ValueError("Unexpected existing tunnel directory")
            os.fchmod(fd,mode)
        os.fsync(fd)
    finally:
        os.close(fd)
    sync_dir(path.parent)
    trusted_dir(path,mode,uid)


def available(port):
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


def select_health_port(ports, candidates=None):
    excluded = PROTECTED_PORTS | set(ports.values())
    for port in ([8788, *range(18788, 18916)] if candidates is None else candidates):
        if 1024 <= port <= 65535 and port not in excluded and available(port):
            return port
    raise ValueError("No safe loopback tunnel health port available")


def render_unit(mcp_port, health_port):
    if (any(type(p) is not int or not 1024 <= p <= 65535 for p in (mcp_port, health_port))
            or mcp_port == health_port or health_port in PROTECTED_PORTS):
        raise ValueError("Invalid managed tunnel ports")
    return f"""[Unit]
Description=CPTR OpenAI Secure MCP Tunnel (outbound only)
Requires=cptr-mcp.service
After=cptr-mcp.service network-online.target
Wants=network-online.target
ConditionPathExists=/etc/cptr/tunnel/ready

[Service]
Type=simple
User=cptr
Group=cptr
EnvironmentFile=/etc/cptr/tunnel/tunnel.env
LoadCredential=runtime.key:/etc/cptr/tunnel/runtime.key
LoadCredential=mcp.header:/etc/cptr/tunnel/mcp.header
ExecStart=/opt/cptr/tunnel-runtime/tunnel-client run --control-plane.api-key file:%d/runtime.key --mcp.server-url http://127.0.0.1:{mcp_port}/mcp --mcp.extra-headers "Authorization: file:%d/mcp.header" --mcp.discovery-extra-headers "Authorization: file:%d/mcp.header" --mcp.oauth-discovery=disabled --mcp.startup-wait-timeout=60s --health.listen-addr 127.0.0.1:{health_port} --log.level=info
Restart=always
RestartSec=5
RestartPreventExitStatus=2
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""


def credential_files(tunnel_id, runtime_key, mcp_bearer, old_id=None):
    if (not re.fullmatch(r"tunnel_(?:[a-z0-9]{4}_)?[a-f0-9]{32}", tunnel_id)
            or tunnel_id == old_id):
        raise ValueError("A distinct CPTR tunnel identifier is required")
    if (not re.fullmatch(r"sk-[A-Za-z0-9_-]{20,512}", runtime_key)
            or runtime_key.startswith("sk-admin-") or "REPLACE" in runtime_key):
        raise ValueError("A restricted runtime key is required")
    if not re.fullmatch(r"[A-Za-z0-9_-]{64}", mcp_bearer):
        raise ValueError("Invalid sealed MCP credential")
    return {"tunnel.env": f"CONTROL_PLANE_TUNNEL_ID={tunnel_id}\n".encode(),
            "runtime.key": (runtime_key+"\n").encode(),
            "mcp.header": ("Bearer "+mcp_bearer+"\n").encode()}


def existing_simple_mcp_id():
    # The old tunnel ID is compared locally only. Never read or copy its key
    # into the new configuration or change the old service.
    import pwd
    uid = int(os.environ.get("SUDO_UID", "0"))
    if uid == 0:
        return None
    account = pwd.getpwuid(uid)
    path = Path(account.pw_dir)/".config/local-mcp/tunnel.env"
    if not os.path.lexists(path):
        return None
    raw = read_file(path,uid=uid,mode=0o600,limit=8192)
    lines=[line for line in raw.decode("ascii").splitlines()
           if line.startswith("CONTROL_PLANE_TUNNEL_ID=")]
    if len(lines)!=1: raise ValueError("Cannot establish distinct existing tunnel identity")
    return lines[0].split("=",1)[1]


def protected_identity_digest():
    old=existing_simple_mcp_id()
    return (hashlib.sha256(old.encode("ascii")).hexdigest() if old else "none").encode()+b"\n"


def check_protected_identity(tunnel_id):
    stored=read_file(CONFIG/"protected-tunnel-id.sha256",mode=0o600).decode("ascii").strip()
    if stored!="none" and (not re.fullmatch("[a-f0-9]{64}",stored)
                            or hashlib.sha256(tunnel_id.encode("ascii")).hexdigest()==stored):
        raise ValueError("A distinct CPTR tunnel identifier is required")


def current_binding(release):
    if not re.fullmatch(r"/opt/cptr/releases/[A-Za-z0-9_-]+", release):
        raise ValueError("Invalid local release")
    for directory in (STATE, Path("/etc/cptr"), Path("/opt/cptr"), UNIT.parent):
        trusted_dir(directory)
    install=json.loads(read_file(STATE/"installer.json", mode=0o600))
    qual=json.loads(read_file(STATE/"qualification.json", mode=0o600))
    pipeline=json.loads(read_file(STATE.parent/".cptr-development-pipeline.json",mode=0o600))
    manifest=install.get("manifest")
    if (install.get("phase")!="committed" or qual.get("phase")!="qualified"
            or not isinstance(manifest,dict) or qual.get("binding")!=manifest
            or manifest.get("release")!=release or pipeline.get("stage")!="install-complete"
            or pipeline.get("artifact_digest")!=manifest.get("artifact_digest")):
        raise ValueError("Local installation and qualification must be committed")
    digest=manifest.get("artifact_digest","")
    if not re.fullmatch("[a-f0-9]{64}",digest): raise ValueError("Invalid release digest")
    envpath=Path("/etc/cptr/mcp.env")
    raw=read_file(envpath, mode=0o640)
    if raw!=read_file(Path(release)/"bundle/mcp.env",mode=0o600):
        raise ValueError("Installed MCP environment does not match the sealed bundle")
    env=dict(line.split("=",1) for line in raw.decode("ascii").splitlines())
    ports=runpy.run_path(str(BASE/"host-ports.py"))["read_ports"]()
    if (env.get("HOST")!="127.0.0.1" or env.get("PORT")!=str(ports["mcp"])
            or env.get("CPTR_BASE_URL")!=f"http://127.0.0.1:{ports['backend']}"):
        raise ValueError("MCP port binding changed")
    return {"release":release,"artifact_digest":digest,"mcp_port":ports["mcp"]},ports,env["MCP_ACCESS_TOKEN"]


def read_plan(binding, ports):
    path=STATE/"openai-tunnel.json"
    plan=json.loads(read_file(path,mode=0o600))
    if (set(plan)!={"version","release","artifact_digest","mcp_port","health_port","binary_sha256"}
            or plan["version"]!=1 or any(plan[k]!=v for k,v in binding.items())
            or type(plan["health_port"]) is not int
            or plan["health_port"] in PROTECTED_PORTS|set(ports.values())
            or not 1024<=plan["health_port"]<=65535
            or not re.fullmatch("[a-f0-9]{64}",plan["binary_sha256"])):
        raise ValueError("Managed tunnel plan binding changed")
    return plan


def manage_script(release):
    """A stable, release-bound local entry point; no credentials in argv."""
    if not re.fullmatch(r"/opt/cptr/releases/[A-Za-z0-9_-]+",release):
        raise ValueError("Invalid release path")
    install=BASE.parent/"install.sh"
    return ("#!/bin/sh\nset -eu\n"
            'case "${1:-}" in configure|activate|status) ;; *) echo "Usage: manage configure|activate|status" >&2; exit 64;; esac\n'
            '[ "$#" -eq 1 ] || exit 64\n'
            f'exec /bin/bash {shlex.quote(str(install))} --openai-tunnel "$1" {shlex.quote(release)}\n').encode()


def verify_prepared(plan):
    trusted_dir(RUNTIME,0o755)
    trusted_dir(CONFIG,0o700)
    binary=read_file(RUNTIME/"tunnel-client",mode=0o555,limit=100*1024*1024)
    if hashlib.sha256(binary).hexdigest()!=plan["binary_sha256"]:
        raise ValueError("Managed tunnel binary changed")
    if read_file(RUNTIME/"manage",mode=0o555)!=manage_script(plan["release"]):
        raise ValueError("Managed tunnel entry point changed")
    if read_file(UNIT,mode=0o644)!=render_unit(plan["mcp_port"],plan["health_port"]).encode():
        raise ValueError("Managed tunnel unit changed")


def prepare(binding,ports,archive):
    # Copy the already acquired archive bytes into an isolated root-owned
    # extraction; verify the official pinned archive digest before extraction.
    expected=ARCHIVES.get(platform.machine())
    raw=read_file(Path(archive),uid=None,limit=100*1024*1024)
    if not expected or hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError("Official tunnel archive digest mismatch")
    extract=runpy.run_path(str(BASE/"extract-tunnel.py"))["extract"]
    with tempfile.TemporaryDirectory(prefix="cptr-tunnel-extract-",dir=STATE) as tmp:
        binary=Path(tmp)/"tunnel-client"
        extract(io.BytesIO(raw),binary)
        data=read_file(binary,mode=0o700,limit=100*1024*1024)
    digest=hashlib.sha256(data).hexdigest()
    plan_path=STATE/"openai-tunnel.json"
    if os.path.lexists(plan_path):
        plan=read_plan(binding,ports)
        if plan["binary_sha256"]!=digest: raise ValueError("Managed tunnel binary binding changed")
    else:
        if os.path.lexists(UNIT) or os.path.lexists(RUNTIME) or os.path.lexists(CONFIG):
            raise ValueError("Existing unmanaged tunnel resources; refusing replacement")
        plan={"version":1,**binding,"health_port":select_health_port(ports),"binary_sha256":digest}
        ensure_file(plan_path,(json.dumps(plan,sort_keys=True)+"\n").encode(),0o600)
    ensure_dir(RUNTIME,0o755,recover_private=True);ensure_dir(CONFIG,0o700)
    ensure_file(RUNTIME/"tunnel-client",data,0o555)
    ensure_file(RUNTIME/"manage",manage_script(plan["release"]),0o555)
    ensure_file(CONFIG/"protected-tunnel-id.sha256",protected_identity_digest(),0o600)
    ensure_file(UNIT,render_unit(plan["mcp_port"],plan["health_port"]).encode(),0o644)
    verify_prepared(plan)
    subprocess.run(["/usr/bin/systemd-analyze","verify",str(UNIT)],check=True)
    subprocess.run(["/usr/bin/systemctl","daemon-reload"],check=True)
    print(f"Prepared authenticated outbound tunnel; local health port {plan['health_port']}. New credentials required.")


def effective_mcp_port(plan):
    """Recognize only our root-managed release-bound private connector drop-in."""
    path=UNIT.parent/"cptr-tunnel.service.d/50-private-connector.conf"
    if not os.path.lexists(path):
        return plan["mcp_port"]
    trusted_dir(path.parent,0o755)
    if set(x.name for x in path.parent.iterdir())!={path.name}:
        raise ValueError("Unexpected tunnel drop-in resources")
    profile=json.loads(read_file(STATE/"tunnel-connector.json",mode=0o600))
    port=profile.get("port")
    if (profile.get("release")!=plan["release"] or profile.get("artifact_digest")!=plan["artifact_digest"]
            or profile.get("health_port")!=plan["health_port"] or type(port) is not int
            or port==plan["mcp_port"] or port in PROTECTED_PORTS):
        raise ValueError("Invalid private connector binding")
    start=next(line for line in render_unit(port,plan["health_port"]).splitlines() if line.startswith("ExecStart="))
    expected=("[Unit]\nRequires=cptr-tunnel-mcp.service\nAfter=cptr-tunnel-mcp.service\n\n[Service]\nExecStart=\n"+start+"\n").encode()
    if read_file(path,mode=0o644)!=expected:
        raise ValueError("Unexpected private connector drop-in")
    return port


def state_value(prop):
    return subprocess.check_output(["/usr/bin/systemctl","show","-p",prop,"--value",UNIT_NAME],
                                   text=True,timeout=10).strip()


def ready(plan):
    if state_value("ActiveState")!="active": return False
    pid=state_value("MainPID")
    if not pid.isdecimal() or int(pid)<=1:return False
    listeners=subprocess.check_output(["/usr/bin/ss","-H","-ltnp",f"sport = :{plan['health_port']}"],
                                      text=True,timeout=5)
    if not re.search(rf"\bpid={pid},",listeners) or f"127.0.0.1:{plan['health_port']}" not in listeners:
        return False
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            raise OSError("Tunnel health redirect refused")
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect()).open(
            f"http://127.0.0.1:{plan['health_port']}/readyz",timeout=3) as response:
            return response.status==200
    except OSError:
        return False


def activate(plan,bearer):
    verify_prepared(plan)
    effective_mcp_port(plan)
    if read_file(CONFIG/"ready",mode=0o600)!=b"configured\n":
        raise ValueError("Missing tunnel readiness marker")
    env=read_file(CONFIG/"tunnel.env",mode=0o600).decode("ascii")
    runtime=read_file(CONFIG/"runtime.key",mode=0o600).decode("ascii").rstrip("\n")
    match=re.fullmatch(r"CONTROL_PLANE_TUNNEL_ID=([^\n]+)\n",env)
    if not match: raise ValueError("Invalid tunnel environment")
    check_protected_identity(match.group(1))
    expected=credential_files(match.group(1),runtime,bearer,existing_simple_mcp_id())
    for name,data in expected.items():
        if read_file(CONFIG/name,mode=0o600)!=data:raise ValueError("Tunnel credential binding changed")
    already=state_value("ActiveState")=="active"
    if not already and not available(plan["health_port"]):
        raise ValueError("Assigned health port is occupied")
    try:
        if not already:
            subprocess.run(["/usr/bin/systemctl","start",UNIT_NAME],check=True,timeout=60)
        deadline=time.monotonic()+75
        while time.monotonic()<deadline:
            if ready(plan):
                subprocess.run(["/usr/bin/systemctl","enable",UNIT_NAME],check=True,timeout=30)
                print("CPTR Secure MCP Tunnel ready and enabled at boot")
                return
            time.sleep(2)
        raise ValueError("CPTR tunnel did not reach ready state")
    except BaseException:
        if not already:
            subprocess.run(["/usr/bin/systemctl","stop",UNIT_NAME],check=False,timeout=30)
        raise


def main(args):
    if os.geteuid()!=0:
        raise ValueError("Root required")
    os.umask(0o077)
    trusted_dir(BASE)
    if len(args)<2 or args[0] not in ("prepare","configure","activate","status"):
        raise ValueError("Usage: --openai-tunnel prepare RELEASE VERIFIED_ARCHIVE | configure|activate|status RELEASE")
    action,release,*rest=args
    if len(rest)!=(1 if action=="prepare" else 0):raise ValueError("Invalid tunnel arguments")
    with runpy.run_path(str(BASE/"global-installer-lock.py"))["locked"]():
        binding,ports,bearer=current_binding(release)
        if action=="prepare":
            prepare(binding,ports,rest[0]);return
        plan=read_plan(binding,ports);verify_prepared(plan)
        if action=="configure":
            if not sys.stdin.isatty():raise ValueError("Interactive terminal required for tunnel credentials")
            print("Enter the NEW tunnel ID and a Tunnels Read + Use runtime key; no admin key.")
            tunnel_id=input("Tunnel ID: ").strip()
            check_protected_identity(tunnel_id)
            values=credential_files(tunnel_id,getpass.getpass("Restricted runtime API key: ").strip(),
                                    bearer,existing_simple_mcp_id())
            for name,data in values.items():ensure_file(CONFIG/name,data,0o600)
            ensure_file(CONFIG/"ready",b"configured\n",0o600)
            activate(plan,bearer)
        elif action=="activate":activate(plan,bearer)
        else:
            print(f"prepared=yes configured={'yes' if (CONFIG/'ready').is_file() else 'no'} "
                  f"active={state_value('ActiveState')} enabled={state_value('UnitFileState')} "
                  f"health_port={plan['health_port']} target_port={effective_mcp_port(plan)} ready={'yes' if ready(plan) else 'no'}")


if __name__=="__main__":
    try:main(sys.argv[1:])
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
        # Exceptions from external command runners can contain arguments;
        # those arguments contain file references only, never credential bytes.
        print("CPTR managed tunnel: "+str(error),file=sys.stderr)
        raise SystemExit(65)
