#!/usr/bin/env python3
"""Operator-approved development scopes for the existing dedicated ASUS key.

Retain the principal, token, transport, root approval and secret/delegation
guards. No filesystem ACL broadening, service restart or credential rotation.
"""
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

BASE=Path(__file__).resolve().parent
C=runpy.run_path(str(BASE/"tunnel-connector-runtime.py"))
T=C["T"];STATE=T["STATE"];CONFIG=T["CONFIG"]
ORIGINAL=STATE/"asus-system-check.json"
EXTENSION=STATE/"asus-development-scopes.json"
OLD=list(C["ASUS_SCOPES"])
NEW=[*OLD,"coding:write","command:external"]
GUARDS=["root_prompt_approval","delegation_prompt_approval","secret_write_prompt_approval",
        "network_operation_approval","package_install_approval","destructive_shell_approval"]

def record(value):
    return (json.dumps(value,sort_keys=True)+"\n").encode()

def effective_scopes(plan):
    if not os.path.lexists(EXTENSION):return OLD
    e=json.loads(T["read_file"](EXTENSION,mode=0o600))
    expected={"version":1,"original_plan_sha256":hashlib.sha256(record(plan)).hexdigest(),
              "principal_id":plan["principal_id"],"key_id":plan["key_id"],
              "scopes":NEW,"required_guards":GUARDS}
    if e!=expected or plan["scopes"]!=OLD:
        raise ValueError("ASUS development authorization binding changed")
    return NEW

DB_CODE=r'''
import asyncio,json,sys
from sqlalchemy import select
from cptr.models import Auth, User, ControlApiKey
from cptr.services.control_scopes import normalize_control_scopes
from cptr.services.guard_controls import guard_policy_service
from cptr.utils.db import get_db,close_db
async def run():
    p=json.load(sys.stdin)
    try:
        async with await get_db() as db:
            base=(await db.execute(select(ControlApiKey,User).select_from(ControlApiKey).join(Auth,Auth.user_id==ControlApiKey.user_id).join(User,User.id==ControlApiKey.user_id).where(Auth.username=="cptr-oneclick",ControlApiKey.name=="oneclick-readonly"))).all()
            assert len(base)==1 and base[0][1].role=="user" and set(base[0][0].scopes)=={"workspace:read","task:read","coding:read","git:read"} and base[0][0].key_hash==p["bootstrap_key_digest"]
            owner=await db.get(User,p["principal_id"])
            auth=(await db.scalars(select(Auth).where(Auth.username==p["username"]))).all()
            keys=(await db.scalars(select(ControlApiKey).where(ControlApiKey.user_id==p["principal_id"]))).all()
            assert owner and owner.role=="user" and len(auth)==1 and auth[0].user_id==owner.id and auth[0].password is None
            assert len(keys)==1 and keys[0].id==p["key_id"] and keys[0].name==p["key_name"] and keys[0].key_hash==p["key_digest"]
            assert list(keys[0].scopes) in [p["old_scopes"],p["new_scopes"]]
        for guard in p["guards"]:
            assert await guard_policy_service.is_enabled(p["principal_id"],guard), "Required approval guard disabled"
        async with await get_db() as db:
            key=await db.get(ControlApiKey,p["key_id"])
            assert key and key.user_id==p["principal_id"] and key.key_hash==p["key_digest"] and list(key.scopes) in [p["old_scopes"],p["new_scopes"]]
            key.scopes=normalize_control_scopes(p["new_scopes"])
            await db.commit()
        async with await get_db() as db:
            key=await db.get(ControlApiKey,p["key_id"])
            assert list(key.scopes)==p["new_scopes"]
        print("Native coding-write and external-command scopes enabled; approval guards verified; same principal and key.")
    finally:await close_db()
asyncio.run(run())
'''

def provision(release):
    with runpy.run_path(str(BASE/"global-installer-lock.py"))["locked"]():
        binding,ports,bearer=T["current_binding"](release)
        tplan=T["read_plan"](binding,ports);connector=C["profile"](binding,tplan)
        C["verify"](connector)
        p=json.loads(T["read_file"](ORIGINAL,mode=0o600))
        if (p["scopes"]!=OLD or p["release"]!=binding["release"]
                or p["artifact_digest"]!=binding["artifact_digest"]
                or p["port"]!=connector["port"]):raise ValueError("Original principal changed")
        ext={"version":1,"original_plan_sha256":hashlib.sha256(record(p)).hexdigest(),
             "principal_id":p["principal_id"],"key_id":p["key_id"],
             "scopes":NEW,"required_guards":GUARDS}
        T["ensure_file"](EXTENSION,record(ext),0o600)
        assert effective_scopes(p)==NEW
        payload={**p,"old_scopes":OLD,"new_scopes":NEW,"guards":GUARDS}
        subprocess.run(["/usr/sbin/runuser","-u","cptr","--","/usr/bin/env","CPTR_DATA_DIR=/var/lib/cptr/data",
                        release+"/computer/.venv/bin/python","-IB","-c",DB_CODE],
                       input=json.dumps(payload),text=True,check=True,timeout=45)
        C["verify"](connector)
        print("Connector credentials unchanged; no restart or root grant.")

if __name__=="__main__":
    try:
        if os.geteuid()!=0 or len(sys.argv)!=2:raise ValueError("Root and bound release required")
        os.umask(0o077);T["trusted_dir"](BASE);provision(sys.argv[1])
    except Exception:
        print("ASUS development authorization did not complete; inspect protected state.",file=sys.stderr)
        sys.exit(65)
