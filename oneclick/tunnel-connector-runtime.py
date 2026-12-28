#!/usr/bin/env python3
"""Separate, hash-bound private connector runtime; never mutate a sealed release."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

BASE=Path(__file__).resolve().parent
T=runpy.run_path(str(BASE/"openai-tunnel-runtime.py"))
STATE=T["STATE"]
CONFIG=T["CONFIG"]
ROOT=Path("/opt/cptr/tunnel-connector")
UNIT=Path("/etc/systemd/system/cptr-tunnel-mcp.service")
DROPIN=Path("/etc/systemd/system/cptr-tunnel.service.d/50-private-connector.conf")
PROFILE=STATE/"tunnel-connector.json"

def inventory(root, *, sealed=False):
    root=Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError("Invalid connector dist")
    if sealed:T["trusted_dir"](root,0o755)
    files={}
    total=0
    for directory,dirs,names in os.walk(root,followlinks=False):
        for name in dirs+names:
            path=Path(directory)/name
            info=path.lstat()
            if stat.S_ISDIR(info.st_mode):
                if sealed:T["trusted_dir"](path,0o755)
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise ValueError("Connector dist must contain only private regular files")
            rel=path.relative_to(root).as_posix()
            if not re.fullmatch(r"[A-Za-z0-9_.@/-]+",rel):raise ValueError("Unexpected connector artifact path")
            data=T["read_file"](path,uid=0 if sealed else None,mode=0o444 if sealed else None,limit=20*1024*1024)
            total+=len(data)
            if total>64*1024*1024 or len(files)>10000:raise ValueError("Connector dist exceeds bounded size")
            files[rel]=data
    if "server/index.js" not in files:raise ValueError("Missing connector entrypoint")
    h=hashlib.sha256()
    for rel,data in sorted(files.items()):
        h.update(rel.encode()+b"\0"+str(len(data)).encode()+b"\0"+hashlib.sha256(data).digest())
    return h.hexdigest(),files


def connector_unit(commit):
    if not re.fullmatch("[a-f0-9]{40}",commit):raise ValueError("Invalid connector source commit")
    root=ROOT/commit
    return f"""[Unit]
Description=CPTR private tunnel connector profile
Requires=cptr-backend.service
After=cptr-backend.service network.target

[Service]
Type=simple
User=cptr
Group=cptr
WorkingDirectory={root}
EnvironmentFile=/etc/cptr/tunnel/connector.env
Environment=PATH=/opt/cptr-toolchain/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=/opt/cptr-toolchain/bin/node {root}/dist/server/index.js
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""


def tunnel_dropin(port,health):
    if port in T["PROTECTED_PORTS"]:raise ValueError("Protected port")
    start=next(l for l in T["render_unit"](port,health).splitlines() if l.startswith("ExecStart="))
    return "[Unit]\nRequires=cptr-tunnel-mcp.service\nAfter=cptr-tunnel-mcp.service\n\n[Service]\nExecStart=\n"+start+"\n"


def profile(binding,plan):
    p=json.loads(T["read_file"](PROFILE,mode=0o600))
    if (set(p) not in ({"version","release","artifact_digest","plugin_commit","dist_digest","port","health_port"}, {"version","release","artifact_digest","plugin_commit","dist_digest","port","health_port","headless"})
        or ("headless" in p and p["headless"] is not True)
        or p["version"]!=1 or p["release"]!=binding["release"] or p["artifact_digest"]!=binding["artifact_digest"]
        or p["health_port"]!=plan["health_port"] or not re.fullmatch("[a-f0-9]{40}",p["plugin_commit"])
        or not re.fullmatch("[a-f0-9]{64}",p["dist_digest"]) or type(p["port"]) is not int
        or not 1024<=p["port"]<=65535 or p["port"] in T["PROTECTED_PORTS"]|{plan["mcp_port"],plan["health_port"]}):
        raise ValueError("Connector profile binding changed")
    return p


ASUS_SCOPES = ["workspace:read","task:read","coding:read","git:read",
               "task:write","command:execute"]


def base_env(port):
    raw=T["read_file"](Path("/etc/cptr/mcp.env"),mode=0o640)
    lines=raw.decode("ascii").splitlines()
    if sum(x.startswith("PORT=") for x in lines)!=1:raise ValueError("Invalid MCP port environment")
    return ("\n".join(f"PORT={port}" if x.startswith("PORT=") else x for x in lines)+"\n").encode()


def scoped_env(port,plan,key):
    if (plan.get("port")!=port or plan.get("scopes")!=ASUS_SCOPES
            or not re.fullmatch(r"[a-f0-9]{64}",key)
            or hashlib.sha256(key.encode()).hexdigest()!=plan.get("key_digest")):
        raise ValueError("Invalid ASUS system-check credential binding")
    lines=base_env(port).decode("ascii").splitlines()
    if sum(x.startswith("CPTR_API_TOKEN=") for x in lines)!=1:raise ValueError("Invalid backend token environment")
    return ("\n".join(f"CPTR_API_TOKEN={key}" if x.startswith("CPTR_API_TOKEN=") else x for x in lines)+"\n").encode()


def expected_env(port):
    marker=CONFIG/"asus-system-check.active"
    if not os.path.lexists(marker):return base_env(port)
    raw=T["read_file"](STATE/"asus-system-check.json",mode=0o600)
    plan=json.loads(raw)
    if T["read_file"](marker,mode=0o600)!=hashlib.sha256(raw).hexdigest().encode()+b"\n":
        raise ValueError("ASUS scoped key activation marker changed")
    profile=json.loads(T["read_file"](PROFILE,mode=0o600))
    if plan.get("release")!=profile.get("release") or plan.get("artifact_digest")!=profile.get("artifact_digest"):
        raise ValueError("ASUS scoped key release binding changed")
    key=T["read_file"](CONFIG/"asus-system-check.key",mode=0o600).decode("ascii").strip()
    return scoped_env(port,plan,key)


def verify_runtime(p):
    root=ROOT/p["plugin_commit"]
    T["trusted_dir"](ROOT,0o755);T["trusted_dir"](root,0o755)
    digest,files=inventory(root/"dist",sealed=True)
    if digest!=p["dist_digest"] or "server/index.js" not in files:raise ValueError("Connector content changed")
    deps=Path(p["release"])/"plugin/node_modules"
    if not (root/"node_modules").is_symlink() or os.readlink(root/"node_modules")!=str(deps):
        raise ValueError("Connector dependency binding changed")
    if T["read_file"](root/"package.json",mode=0o444)!=T["read_file"](Path(p["release"])/"plugin/package.json"):
        raise ValueError("Connector package binding changed")


def verify(p):
    verify_runtime(p)
    if T["read_file"](UNIT,mode=0o644)!=connector_unit(p["plugin_commit"]).encode():
        raise ValueError("Connector unit changed")
    if T["read_file"](CONFIG/"connector.env",mode=0o600)!=expected_env(p["port"]):
        raise ValueError("Connector environment changed")


def publish_runtime(p,files):
    commit=p["plugin_commit"]
    root=ROOT/commit
    for d in (ROOT,root,root/"dist"):
        T["ensure_dir"](d,0o755,recover_private=True)
    for rel,data in sorted(files.items()):
        target=root/"dist"/rel
        if not target.is_relative_to(root/"dist"):raise ValueError("Connector path escaped")
        for parent in reversed(target.parent.parents):
            if parent.is_relative_to(root/"dist"):
                T["ensure_dir"](parent,0o755,recover_private=True)
        T["ensure_dir"](target.parent,0o755,recover_private=True)
        T["ensure_file"](target,data,0o444)
    deps=Path(p["release"])/"plugin/node_modules"
    if not os.path.lexists(root/"node_modules"):
        (root/"node_modules").symlink_to(deps)
        T["sync_dir"](root)
    pkg=T["read_file"](Path(p["release"])/"plugin/package.json")
    T["ensure_file"](root/"package.json",pkg,0o444)
    verify_runtime(p)


def prepare(binding,ports,plan,dist,commit,digest):
    if not re.fullmatch("[a-f0-9]{40}",commit) or not re.fullmatch("[a-f0-9]{64}",digest):
        raise ValueError("Invalid connector identity")
    actual,files=inventory(dist)
    if actual!=digest or "server/index.js" not in files:raise ValueError("Connector artifact digest mismatch")
    if os.path.lexists(PROFILE):
        p=profile(binding,plan)
        if p["plugin_commit"]!=commit or p["dist_digest"]!=digest:raise ValueError("Existing connector immutable identity differs")
    else:
        if any(os.path.lexists(path) for path in (ROOT,UNIT,CONFIG/"connector.env",DROPIN)):
            raise ValueError("Unmanaged connector resources exist")
        port=T["select_health_port"]({**ports,"health":plan["health_port"]},[8789,*range(18789,18916)])
        p={"version":1,"release":binding["release"],"artifact_digest":binding["artifact_digest"],
           "plugin_commit":commit,"dist_digest":digest,"port":port,"health_port":plan["health_port"]}
        T["ensure_file"](PROFILE,(json.dumps(p,sort_keys=True)+"\n").encode(),0o600)
    publish_runtime(p,files)
    T["ensure_file"](CONFIG/"connector.env",expected_env(p["port"]),0o600)
    T["ensure_file"](UNIT,connector_unit(commit).encode(),0o644)
    verify(p)
    subprocess.run(["systemd-analyze","verify",str(UNIT)],check=True,timeout=30)
    subprocess.run(["systemctl","daemon-reload"],check=True,timeout=30)
    print("Prepared private connector runtime on loopback port",p["port"])


def active(unit):
    return subprocess.check_output(["systemctl","show","-p","ActiveState","--value",unit],text=True,timeout=10).strip()=="active"


def authenticated_catalog(p,bearer):
    url=f"http://127.0.0.1:{p['port']}/mcp"
    base={"Content-Type":"application/json","Accept":"application/json, text/event-stream"}
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def request(method,params,headers):
        body=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode()
        with opener.open(urllib.request.Request(url,body,headers),timeout=5) as r:
            ct=r.headers.get("Content-Type","");raw=r.read(2*1024*1024)
        if "text/event-stream" in ct:
            raw=next(line[5:].strip() for line in raw.splitlines() if line.startswith(b"data:"))
        return json.loads(raw)
    try:
        request("tools/list",{},base)
    except urllib.error.HTTPError as e:
        if e.code not in (401,403):raise
    else:
        raise ValueError("Unauthenticated connector unexpectedly accepted")
    headers={**base,"Authorization":"Bearer "+bearer}
    meta={"io.modelcontextprotocol/protocolVersion":"2026-07-28",
          "io.modelcontextprotocol/clientInfo":{"name":"cptr-connector-readiness","version":"1"},
          "io.modelcontextprotocol/clientCapabilities":{}}
    result=request("server/discover",{"_meta":meta},{**headers,"MCP-Protocol-Version":"2026-07-28","Mcp-Method":"server/discover"})
    if "error" in result or "result" not in result:raise ValueError("Modern discovery failed")
    if p.get("headless") and "resources" in result["result"].get("capabilities",{}):
        raise ValueError("Private headless connector advertises unreadable resources")
    for modern in (False,True):
        result=request("tools/list",{"_meta":meta} if modern else {},{**headers,**({"MCP-Protocol-Version":"2026-07-28","Mcp-Method":"tools/list"} if modern else {})})
        tools=result["result"]["tools"]
        if not tools or any(t.get("_meta",{}).get("securitySchemes")!=[{"type":"noauth"}] for t in tools):
            raise ValueError("Private connector tool metadata mismatch")
        if p.get("headless") and any("ui" in t.get("_meta",{}) or "openai/outputTemplate" in t.get("_meta",{}) for t in tools):
            raise ValueError("Headless connector advertises widget templates")
    if "cptr_workspace" in {t["name"] for t in tools}:
        result=request("tools/call",{"name":"cptr_workspace","arguments":{"action":"list","payload":{}}},headers)
        if "error" in result or result.get("result",{}).get("isError"):
            raise ValueError("Connector authenticated read-only backend call failed")
        def has_workspaces(value):
            if isinstance(value,dict):
                return isinstance(value.get("workspaces"),list) or any(has_workspaces(v) for v in value.values())
            if isinstance(value,list):return any(has_workspaces(v) for v in value)
            if isinstance(value,str):
                try:return has_workspaces(json.loads(value))
                except (ValueError,TypeError):return False
            return False
        if not has_workspaces(result.get("result",{})):raise ValueError("Connector backend response invalid")
    else:raise ValueError("Expected compact workspace tool missing")
    print("Connector authenticated discovery, private-only metadata, read-only backend call and unauthenticated rejection verified")


def switch(p,plan,bearer):
    verify(p)
    unit="cptr-tunnel-mcp.service";tunnel="cptr-tunnel.service"
    was_active=active(unit)
    if not was_active and not T["available"](p["port"]):raise ValueError("Connector port occupied")
    if was_active and os.path.lexists(DROPIN):
        if T["read_file"](DROPIN,mode=0o644)!=tunnel_dropin(p["port"],p["health_port"]).encode():
            raise ValueError("Unexpected connector drop-in")
        effective=subprocess.check_output(["systemctl","show","-p","ExecStart","--value",tunnel],text=True)
        if f"http://127.0.0.1:{p['port']}/mcp" in effective and T["ready"](plan):
            authenticated_catalog(p,bearer)
            print("Managed tunnel is already using the verified private connector runtime")
            return
    switched=False
    try:
        if not was_active:subprocess.run(["systemctl","start",unit],check=True,timeout=60)
        deadline=time.monotonic()+30
        while True:
            try:
                if active(unit):
                    authenticated_catalog(p,bearer);break
            except (urllib.error.URLError,TimeoutError):
                pass
            if time.monotonic()>=deadline:raise ValueError("Private connector not ready")
            time.sleep(1)
        if not active(tunnel):raise ValueError("Existing managed tunnel is not active; refuse switch")
        if not os.path.lexists(DROPIN.parent):
            T["ensure_dir"](DROPIN.parent,0o755,recover_private=True)
        T["trusted_dir"](DROPIN.parent,0o755)
        if set(x.name for x in DROPIN.parent.iterdir())-{DROPIN.name}:
            raise ValueError("Unmanaged tunnel drop-in exists")
        T["ensure_file"](DROPIN,tunnel_dropin(p["port"],p["health_port"]).encode(),0o644)
        switched=True
        subprocess.run(["systemctl","daemon-reload"],check=True,timeout=30)
        subprocess.run(["systemctl","restart",tunnel],check=True,timeout=60)
        deadline=time.monotonic()+80
        while time.monotonic()<deadline:
            if T["ready"](plan):
                print("Managed tunnel now routes to verified private connector runtime; original MCP unchanged")
                return
            time.sleep(2)
        raise ValueError("Managed tunnel did not become ready after connector switch")
    except BaseException:
        if switched and os.path.lexists(DROPIN):
            backup=STATE/("connector-dropin-rollback-"+uuid.uuid4().hex+".conf")
            os.rename(DROPIN,backup);T["sync_dir"](DROPIN.parent);T["sync_dir"](STATE)
            subprocess.run(["systemctl","daemon-reload"],check=True,timeout=30)
            subprocess.run(["systemctl","restart",tunnel],check=True,timeout=60)
        if not was_active:subprocess.run(["systemctl","stop",unit],check=False,timeout=30)
        raise


def record_bytes(value):
    return (json.dumps(value,sort_keys=True)+"\n").encode()


def replace_bound(path,old,new,mode):
    current=T["read_file"](path,mode=mode,limit=max(len(old),len(new)))
    if current==new:return
    if current!=old:raise ValueError("Unexpected connector transition input")
    fd,tmp=tempfile.mkstemp(prefix=".connector-upgrade-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            os.fchmod(stream.fileno(),mode);stream.write(new);stream.flush();os.fsync(stream.fileno())
        os.replace(tmp,path);T["sync_dir"](path.parent)
    finally:
        if os.path.lexists(tmp):os.unlink(tmp)


def wait_catalog(p,bearer):
    deadline=time.monotonic()+35
    while time.monotonic()<deadline:
        try:
            if active("cptr-tunnel-mcp.service"):
                authenticated_catalog(p,bearer)
                return
        except (urllib.error.URLError,TimeoutError):pass
        time.sleep(1)
    raise ValueError("Private connector upgrade readiness failed")


def wait_tunnel(plan):
    unit="cptr-tunnel.service"
    if not active(unit):subprocess.run(["systemctl","start",unit],check=True,timeout=60)
    deadline=time.monotonic()+75
    while time.monotonic()<deadline:
        if T["ready"](plan):return
        time.sleep(2)
    raise ValueError("Tunnel readiness failed after connector upgrade")


def upgrade(binding,ports,plan,dist,commit,digest,bearer):
    if not re.fullmatch("[a-f0-9]{40}",commit) or not re.fullmatch("[a-f0-9]{64}",digest):
        raise ValueError("Invalid upgrade identity")
    actual,files=inventory(dist)
    if actual!=digest:raise ValueError("Invalid upgrade artifact digest")
    current=profile(binding,plan)
    if (not os.path.lexists(DROPIN) or T["read_file"](DROPIN,mode=0o644)!=tunnel_dropin(current["port"],current["health_port"]).encode()):
        raise ValueError("Private connector not switched")
    journal=STATE/("connector-upgrade-"+commit+".json")
    if os.path.lexists(journal):
        intent=json.loads(T["read_file"](journal,mode=0o600))
        old,new=intent["old"],intent["new"]
        if (new["plugin_commit"]!=commit or new["dist_digest"]!=digest or not new.get("headless")
            or current not in (old,new) or new["release"]!=binding["release"] or new["artifact_digest"]!=binding["artifact_digest"]
            or old["port"]!=new["port"] or old["health_port"]!=new["health_port"]):
            raise ValueError("Connector upgrade intent mismatch")
    else:
        verify(current)
        old=current
        new={**old,"plugin_commit":commit,"dist_digest":digest,"headless":True}
        if old==new:
            authenticated_catalog(new,bearer);wait_tunnel(plan);return
        T["ensure_file"](journal,record_bytes({"old":old,"new":new,"version":1}),0o600)
    publish_runtime(new,files)
    oldunit=connector_unit(old["plugin_commit"]).encode()
    newunit=connector_unit(new["plugin_commit"]).encode()
    if current==new and T["read_file"](UNIT,mode=0o644)==newunit and active("cptr-tunnel-mcp.service"):
        try:
            authenticated_catalog(new,bearer);wait_tunnel(plan);return
        except (ValueError,urllib.error.URLError,TimeoutError):
            # A controller may have committed files but died before the
            # service restarted. Replay the bound transition rather than
            # accepting the still-running prior generation.
            pass
    try:
        replace_bound(UNIT,oldunit,newunit,0o644)
        replace_bound(PROFILE,record_bytes(old),record_bytes(new),0o600)
        verify(new)
        subprocess.run(["systemd-analyze","verify",str(UNIT)],check=True,timeout=30)
        subprocess.run(["systemctl","daemon-reload"],check=True,timeout=30)
        subprocess.run(["systemctl","restart","cptr-tunnel-mcp.service"],check=True,timeout=60)
        wait_catalog(new,bearer);wait_tunnel(plan)
        print("Private headless connector upgraded; original release, credentials and tunnel transport preserved")
    except BaseException:
        replace_bound(UNIT,newunit,oldunit,0o644)
        replace_bound(PROFILE,record_bytes(new),record_bytes(old),0o600)
        subprocess.run(["systemctl","daemon-reload"],check=True,timeout=30)
        subprocess.run(["systemctl","restart","cptr-tunnel-mcp.service"],check=True,timeout=60)
        wait_catalog(old,bearer);wait_tunnel(plan)
        raise


def main(args):
    if len(args)==2 and args[0]=="fingerprint":
        print(inventory(args[1])[0]);return
    if os.geteuid()!=0:raise ValueError("Root required")
    os.umask(0o077)
    T["trusted_dir"](BASE)
    if len(args)<2 or args[0] not in ("prepare","switch","status","upgrade"):raise ValueError("Invalid connector action")
    action,release,*rest=args
    with runpy.run_path(str(BASE/"global-installer-lock.py"))["locked"]():
        binding,ports,bearer=T["current_binding"](release)
        plan=T["read_plan"](binding,ports);T["verify_prepared"](plan)
        if action=="prepare" and len(rest)==3:prepare(binding,ports,plan,*rest);return
        if action=="upgrade" and len(rest)==3:upgrade(binding,ports,plan,*rest,bearer);return
        if rest:raise ValueError("Unexpected connector arguments")
        p=profile(binding,plan);verify(p)
        if action=="switch":switch(p,plan,bearer)
        elif action=="status":
            switched=os.path.lexists(DROPIN)
            if switched and T["read_file"](DROPIN,mode=0o644)!=tunnel_dropin(p["port"],p["health_port"]).encode():
                raise ValueError("Unexpected connector drop-in")
            print(f"private_connector_port={p['port']} active={active('cptr-tunnel-mcp.service')} switched={switched} headless={bool(p.get('headless'))}")

if __name__=="__main__":
    try:main(sys.argv[1:])
    except (ValueError,OSError,KeyError,subprocess.SubprocessError) as e:
        print("Private connector operation failed: "+str(e),file=sys.stderr)
        raise SystemExit(65)
