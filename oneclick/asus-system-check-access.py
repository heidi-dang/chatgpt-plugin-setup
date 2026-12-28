#!/usr/bin/env python3
"""Operator-authorized scoped ASUS system-check identity and workspace."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import runpy
import secrets
import stat
import subprocess
import sys
import urllib.request
import uuid

BASE=Path(__file__).resolve().parent
C=runpy.run_path(str(BASE/"tunnel-connector-runtime.py"))
T=C["T"];STATE=T["STATE"];CONFIG=T["CONFIG"]
PLAN=STATE/"asus-system-check.json"
KEY=CONFIG/"asus-system-check.key"
MARKER=CONFIG/"asus-system-check.active"
WORKSPACE=Path("/var/lib/cptr/data/asus-system-check")
USERNAME="cptr-asus-system-check"
KEYNAME="asus-system-check"
SCOPES=C["ASUS_SCOPES"]

# Use the application's existing SQLAlchemy model and normal key principal.
# User has explicitly authorized a separate, scoped API-only identity and
# dedicated workspace. No mutation of the existing bootstrap identity.
DB_CODE=r'''
import asyncio,json,sys,time
from sqlalchemy import select
from cptr.models import Auth, User, ControlApiKey, Workspace
from cptr.utils.db import get_db,close_db
async def run():
    p=json.load(sys.stdin)
    try:
        async with await get_db() as db:
            old=(await db.execute(select(ControlApiKey,User).select_from(ControlApiKey).join(Auth,Auth.user_id==ControlApiKey.user_id).join(User,User.id==ControlApiKey.user_id).where(Auth.username=="cptr-oneclick",ControlApiKey.name=="oneclick-readonly"))).all()
            assert len(old)==1 and old[0][1].role=="user" and set(old[0][0].scopes)=={"workspace:read","task:read","coding:read","git:read"}
            assert old[0][0].key_hash==p["bootstrap_key_digest"]
            owner=await db.get(User,p["principal_id"])
            named=(await db.scalars(select(Auth).where(Auth.username==p["username"]))).all()
            if owner is None:
                assert not named
                owner=User(id=p["principal_id"],display_name="ASUS system check",role="user",created_at=int(time.time()),settings={})
                db.add(owner);await db.flush()
                db.add(Auth(user_id=owner.id,username=p["username"],password=None))
            else:
                assert owner.role=="user" and len(named)==1 and named[0].user_id==owner.id and named[0].password is None
            keys=(await db.scalars(select(ControlApiKey).where(ControlApiKey.user_id==owner.id))).all()
            if keys:
                assert len(keys)==1 and keys[0].id==p["key_id"] and keys[0].name==p["key_name"] and keys[0].key_hash==p["key_digest"] and list(keys[0].scopes)==p["scopes"]
            else:
                db.add(ControlApiKey(id=p["key_id"],key_hash=p["key_digest"],user_id=owner.id,name=p["key_name"],scopes=p["scopes"],created_at=int(time.time())))
            workspaces=(await db.scalars(select(Workspace).where(Workspace.user_id==owner.id))).all()
            if workspaces:
                assert len(workspaces)==1 and workspaces[0].id==p["workspace_id"] and workspaces[0].path==p["workspace"]
            else:
                db.add(Workspace(id=p["workspace_id"],user_id=owner.id,path=p["workspace"],name="ASUS System Check",slug="asus-system-check",workspace_type="project",data={},created_at=int(time.time()),updated_at=int(time.time())))
            await db.commit()
        print("Dedicated API-only principal, scoped key and workspace verified.")
    finally:
        await close_db()
asyncio.run(run())
'''


def record(value):return (json.dumps(value,sort_keys=True)+"\n").encode()


def plan_for(binding,connector,bootstrap_digest):
    if os.path.lexists(PLAN):
        p=json.loads(T["read_file"](PLAN,mode=0o600))
        key=T["read_file"](KEY,mode=0o600).decode("ascii").strip()
        if (p["release"]!=binding["release"] or p["artifact_digest"]!=binding["artifact_digest"]
            or p["port"]!=connector["port"] or p["scopes"]!=SCOPES or p["username"]!=USERNAME
            or p["key_name"]!=KEYNAME or p["workspace"]!=str(WORKSPACE)
            or p["bootstrap_key_digest"]!=bootstrap_digest
            or hashlib.sha256(key.encode()).hexdigest()!=p["key_digest"]):
            raise ValueError("ASUS operator plan changed")
        return p,key
    if os.path.lexists(KEY) or os.path.lexists(MARKER):
        raise ValueError("Unexpected unmanaged ASUS credential")
    key=secrets.token_hex(32)
    p={"version":1,"release":binding["release"],"artifact_digest":binding["artifact_digest"],
       "port":connector["port"],"username":USERNAME,"principal_id":str(uuid.uuid4()),"key_id":str(uuid.uuid4()),
       "key_name":KEYNAME,"key_digest":hashlib.sha256(key.encode()).hexdigest(),
       "workspace":str(WORKSPACE),"workspace_id":str(uuid.uuid4()),"scopes":SCOPES,
       "bootstrap_key_digest":bootstrap_digest}
    T["ensure_file"](KEY,(key+"\n").encode(),0o600)
    T["ensure_file"](PLAN,record(p),0o600)
    return p,key


def verify_workspace():
    acct=pwd.getpwnam("cptr")
    if not os.path.lexists(WORKSPACE):
        subprocess.run(["/usr/sbin/runuser","-u","cptr","--","/bin/mkdir","-m","700",str(WORKSPACE)],check=True,timeout=10)
    info=WORKSPACE.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=acct.pw_uid or stat.S_IMODE(info.st_mode)!=0o700:
        raise ValueError("Untrusted dedicated workspace")


def remote_scope_check(p,key,backend_port):
    if type(backend_port) is not int or not 1024 <= backend_port <= 65535:raise ValueError("Invalid persistent backend port")
    url=f"http://127.0.0.1:{backend_port}/api/control/v1/workspaces?include_unavailable=true"
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url,headers={"Authorization":"Bearer "+key}),timeout=5) as response:
        workspaces=json.load(response)["workspaces"]
    if len(workspaces)!=1 or workspaces[0]["workspace_id"]!=p["workspace_id"] or not workspaces[0]["available"]:
        raise ValueError("Dedicated connector workspace identity mismatch")
    print("Scoped backend access verified; one dedicated workspace available.")


def verify_connector_identity(p,bearer):
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url=f"http://127.0.0.1:{p['port']}/mcp"
    body={"jsonrpc":"2.0","id":1,"method":"tools/call",
          "params":{"name":"cptr_workspace","arguments":{"action":"list","payload":{"include_unavailable":True}}}}
    request=urllib.request.Request(url,json.dumps(body).encode(),
        {"Authorization":"Bearer "+bearer,"Content-Type":"application/json","Accept":"application/json,text/event-stream"})
    with opener.open(request,timeout=10) as response:
        raw=response.read(2*1024*1024);content_type=response.headers.get("Content-Type","")
    if "text/event-stream" in content_type:
        raw=next(line[5:].strip() for line in raw.splitlines() if line.startswith(b"data:"))
    result=json.loads(raw)
    def contains_workspace(value):
        if isinstance(value,dict):
            if isinstance(value.get("workspaces"),list):
                return len(value["workspaces"])==1 and value["workspaces"][0].get("workspace_id")==p["workspace_id"]
            return any(contains_workspace(v) for v in value.values())
        if isinstance(value,list):return any(contains_workspace(v) for v in value)
        if isinstance(value,str):
            try:return contains_workspace(json.loads(value))
            except (ValueError,TypeError):return False
        return False
    if "error" in result or result.get("result",{}).get("isError") or not contains_workspace(result):
        raise ValueError("Connector did not use dedicated workspace identity")


def provision(release):
    with runpy.run_path(str(BASE/"global-installer-lock.py"))["locked"]():
        binding,ports,bearer=T["current_binding"](release)
        tplan=T["read_plan"](binding,ports);connector=C["profile"](binding,tplan)
        if not connector.get("headless") or not C["active"]("cptr-tunnel-mcp.service"):
            raise ValueError("Verified private connector required")
        C["verify_runtime"](connector)
        old=C["base_env"](connector["port"])
        bootstrap=dict(line.split("=",1) for line in old.decode("ascii").splitlines())["CPTR_API_TOKEN"]
        p,key=plan_for(binding,connector,hashlib.sha256(bootstrap.encode()).hexdigest())
        verify_workspace()
        scope_helper=BASE/"asus-development-access.py"
        effective=runpy.run_path(str(scope_helper))["effective_scopes"](p) if scope_helper.is_file() else SCOPES
        subprocess.run(["/usr/sbin/runuser","-u","cptr","--","/usr/bin/env","CPTR_DATA_DIR=/var/lib/cptr/data",
                        release+"/computer/.venv/bin/python","-I","-c",DB_CODE],
                       input=json.dumps({**p,"scopes":effective}),text=True,check=True,capture_output=True,timeout=45)
        remote_scope_check(p,key,ports["backend"])
        new=C["scoped_env"](connector["port"],p,key)
        marker=hashlib.sha256(record(p)).hexdigest().encode()+b"\n"
        if os.path.lexists(MARKER) and T["read_file"](MARKER,mode=0o600)==marker and T["read_file"](CONFIG/"connector.env",mode=0o600)==new:
            try:
                C["verify"](connector);verify_connector_identity(p,bearer);C["wait_tunnel"](tplan)
                print("Separate scoped ASUS connector is already active and verified.")
                return
            except (ValueError,urllib.error.URLError,TimeoutError):pass
        T["ensure_file"](MARKER,marker,0o600)
        try:
            C["replace_bound"](CONFIG/"connector.env",old,new,0o600)
            C["verify"](connector)
            subprocess.run(["systemctl","restart","cptr-tunnel-mcp.service"],check=True,timeout=60)
            C["wait_catalog"](connector,bearer);verify_connector_identity(p,bearer);C["wait_tunnel"](tplan)
            print("Separate scoped ASUS connector activated; original read-only bootstrap unchanged.")
        except BaseException:
            C["replace_bound"](CONFIG/"connector.env",new,old,0o600)
            if os.path.lexists(MARKER):
                os.rename(MARKER,STATE/("asus-scope-rollback-"+uuid.uuid4().hex))
                T["sync_dir"](CONFIG);T["sync_dir"](STATE)
            subprocess.run(["systemctl","restart","cptr-tunnel-mcp.service"],check=True,timeout=60)
            C["wait_catalog"](connector,bearer);C["wait_tunnel"](tplan)
            raise


if __name__=="__main__":
    try:
        if os.geteuid()!=0 or len(sys.argv)!=2:raise ValueError("Root and bound release required")
        os.umask(0o077);T["trusted_dir"](BASE);provision(sys.argv[1])
    except Exception:
        print("ASUS scoped access provisioning did not complete; inspect protected state.",file=sys.stderr)
        raise SystemExit(65)
