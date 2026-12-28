#!/usr/bin/env bash
set -euo pipefail
# Authenticated prebuilt consumer acceptance in a private mount namespace.
# Uses ephemeral fixture-only signing keys and fixture-only host state.
if [[ "${1:-}" == --inside ]]; then
  shift
  fixture="$1"
  workspace="$2"
  [[ "$(id -u)" == 0 ]] || exit 77
  [[ -d "$fixture/var_lib" && -d "$fixture/etc_cptr" && -d "$fixture/opt_cptr" ]] || exit 65
  cleanup() {
    local rc=$?
    trap - EXIT
    set +e
    if (( rc != 0 )); then
      for log in "$fixture"/*.log; do
        [[ -f "$log" ]] || continue
        printf -- '--- %s ---\n' "${log##*/}" >&2
        cat "$log" >&2
      done
    fi
    umount /opt/cptr
    umount /etc/cptr
    umount /var/lib
    exit "$rc"
  }
  trap cleanup EXIT
  mount --bind "$fixture/var_lib" /var/lib
  mount --bind "$fixture/etc_cptr" /etc/cptr
  mount --bind "$fixture/opt_cptr" /opt/cptr
  mountpoint -q /var/lib || exit 65
  mountpoint -q /etc/cptr || exit 65
  mountpoint -q /opt/cptr || exit 65
  release="/opt/cptr/releases/fixture-prebuilt"
  stage_name="$(cat "$fixture/stage-name")"
  stage_dir="$fixture/var_lib/cptr-oneclick/$stage_name"
  saved_sig="$fixture/manifest.sig.saved"
  saved_index="$fixture/index.js.saved"
  cp "$stage_dir/manifest.sig" "$saved_sig"
  cp "$release/plugin/dist/server/index.js" "$saved_index"
  db_before="$(sha256sum /var/lib/cptr/data/app.db /var/lib/cptr/data/oneclick-bootstrap.env)"

  echo 'CASE initialize-host authenticated prebuilt --verify success'
  bash "$fixture/source/initialize-host.sh" "$release" --verify >"$fixture/init-ok.log" 2>&1
  grep -q 'Host provisioning journal and owned resources verified' "$fixture/init-ok.log"

  echo 'CASE render-services authenticated prebuilt success'
  bash "$fixture/source/render-services.sh" "$release" "$fixture/rendered" 18080 >"$fixture/render-ok.log" 2>&1
  grep -q "127.0.0.1 --port 18080 --headless" "$fixture/rendered/cptr-backend.service"
  grep -qx 'User=cptr' <(grep '^User=' "$fixture/rendered/cptr-mcp.service")
  grep -q "$release/plugin/dist/server/index.js" "$fixture/rendered/cptr-mcp.service"
  [[ "$(stat -c %a "$fixture/rendered")" == 700 ]]
  [[ "$(stat -c %a "$fixture/rendered/cptr-backend.service")" == 600 ]]
  [[ "$(stat -c %a "$fixture/rendered/cptr-mcp.service")" == 600 ]]

  echo 'CASE initialize-host rejects tampered fixture signature without DB mutation'
  printf 'forged' >> "$stage_dir/manifest.sig"
  rc=0
  bash "$fixture/source/initialize-host.sh" "$release" --verify >"$fixture/init-badsig.log" 2>&1 || rc=$?
  [[ "$rc" != 0 ]]
  grep -q 'Invalid manifest signature' "$fixture/init-badsig.log"
  [[ "$db_before" == "$(sha256sum /var/lib/cptr/data/app.db /var/lib/cptr/data/oneclick-bootstrap.env)" ]]
  cp "$saved_sig" "$stage_dir/manifest.sig"

  echo 'CASE initialize-host authenticates before executing release bootstrap'
  printf 'forged' >> "$stage_dir/manifest.sig"
  rc=0
  bash "$fixture/source/initialize-host.sh" "$release" >"$fixture/init-badsig-run.log" 2>&1 || rc=$?
  cp "$saved_sig" "$stage_dir/manifest.sig"
  [[ "$rc" != 0 && "$rc" != 78 ]]
  grep -q 'Invalid manifest signature' "$fixture/init-badsig-run.log"
  [[ "$db_before" == "$(sha256sum /var/lib/cptr/data/app.db /var/lib/cptr/data/oneclick-bootstrap.env)" ]]

  echo 'CASE render-services rejects tampered fixture signature before output'
  printf 'forged' >> "$stage_dir/manifest.sig"
  rc=0
  bash "$fixture/source/render-services.sh" "$release" "$fixture/render-badsig" 18080 >"$fixture/render-badsig.log" 2>&1 || rc=$?
  cp "$saved_sig" "$stage_dir/manifest.sig"
  [[ "$rc" != 0 && ! -e "$fixture/render-badsig" ]]
  grep -q 'Invalid manifest signature' "$fixture/render-badsig.log"

  echo 'CASE initialize-host rejects missing publication evidence despite valid signature'
  evidence="$fixture/var_lib/cptr-oneclick/sealed-prebuilt-fixture-prebuilt"
  mv -- "$evidence" "$fixture/evidence.saved"
  rc=0
  bash "$fixture/source/initialize-host.sh" "$release" --verify >"$fixture/init-noevidence.log" 2>&1 || rc=$?
  mv -- "$fixture/evidence.saved" "$evidence"
  [[ "$rc" != 0 ]]
  grep -q 'Missing authenticated publication evidence' "$fixture/init-noevidence.log"
  [[ "$db_before" == "$(sha256sum /var/lib/cptr/data/app.db /var/lib/cptr/data/oneclick-bootstrap.env)" ]]

  echo 'CASE initialize-host rejects mutated prebuilt release content'
  printf '\nmutated\n' >> "$release/plugin/dist/server/index.js"
  rc=0
  bash "$fixture/source/initialize-host.sh" "$release" --verify >"$fixture/init-badcontent.log" 2>&1 || rc=$?
  [[ "$rc" != 0 ]]
  grep -q 'Prebuilt content mismatch' "$fixture/init-badcontent.log"
  [[ "$db_before" == "$(sha256sum /var/lib/cptr/data/app.db /var/lib/cptr/data/oneclick-bootstrap.env)" ]]
  cp "$saved_index" "$release/plugin/dist/server/index.js"

  echo 'CASE render-services rejects mutated prebuilt release content'
  printf '\nmutated\n' >> "$release/plugin/dist/server/index.js"
  rc=0
  bash "$fixture/source/render-services.sh" "$release" "$fixture/render-badcontent" 18080 >"$fixture/render-badcontent.log" 2>&1 || rc=$?
  cp "$saved_index" "$release/plugin/dist/server/index.js"
  [[ "$rc" != 0 && ! -e "$fixture/render-badcontent" ]]
  grep -q 'Prebuilt content mismatch' "$fixture/render-badcontent.log"

  echo 'CASE consumers recover after restoring authenticated fixture'
  bash "$fixture/source/initialize-host.sh" "$release" --verify >"$fixture/init-recovered.log" 2>&1
  bash "$fixture/source/render-services.sh" "$release" "$fixture/rendered-2" 18081 >"$fixture/render-recovered.log" 2>&1
  grep -q "127.0.0.1 --port 18081 --headless" "$fixture/rendered-2/cptr-backend.service"
  echo 'PRIVATE_MOUNT_PREBUILT_ACCEPTANCE=PASS'
  exit 0
fi

[[ "$(id -u)" == 0 ]] || { echo 'Root is required for a private mount namespace fixture' >&2; exit 77; }
[[ "${1:-}" == "" ]] || exit 64
workspace="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ ! -e "$workspace/oneclick/prebuilt-trust.pem" && ! -e "$workspace/oneclick/prebuilt-trust.sha256" ]] || {
  echo 'Fixture refuses to overwrite an existing project trust anchor' >&2
  exit 65
}
tmp="$(mktemp -d /tmp/opencode/cptr-prebuilt-ns.XXXXXXXX)"
cleanup_outer() {
  local rc=$?
  trap - EXIT
  rm -rf -- "$tmp"
  exit "$rc"
}
trap cleanup_outer EXIT
chown root:root "$tmp"
chmod 0700 "$tmp"
python3 - "$workspace" "$tmp" <<'PY'
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys

workspace = Path(sys.argv[1])
tmp = Path(sys.argv[2])
source = tmp / "source"
source.mkdir(mode=0o755)

def copy_tree(src, dst):
    for entry in sorted(src.iterdir(), key=lambda p: p.name):
        if entry.name == "__pycache__":
            continue
        target = dst / entry.name
        if entry.is_dir():
            target.mkdir(mode=0o755)
            copy_tree(entry, target)
        elif entry.is_file():
            shutil.copyfile(entry, target)
            mode = 0o755 if entry.stat().st_mode & 0o111 else 0o644
            target.chmod(mode)

copy_tree(workspace / "oneclick", source)

def root_own(path, mode=None):
    for item in [path, *path.rglob("*")]:
        os.chown(item, 0, 0, follow_symlinks=False)
        if mode is not None and item == path:
            item.chmod(mode)
        elif item.is_dir():
            item.chmod(0o755)
        elif item.is_file():
            item.chmod(0o755 if item.stat().st_mode & 0o111 else 0o644)

root_own(source, 0o755)

# Ephemeral fixture-only signing key, never placed in the project tree.
key = tmp / "fixture-key.pem"
subprocess.run(["/usr/bin/openssl", "genpkey", "-algorithm", "EC",
                "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(key)],
               check=True, capture_output=True)
key.chmod(0o600)
pub = tmp / "fixture-pub.pem"
subprocess.run(["/usr/bin/openssl", "pkey", "-in", str(key), "-pubout",
                "-out", str(pub)], check=True, capture_output=True)
pub_data = pub.read_bytes()
(source / "prebuilt-trust.pem").write_bytes(pub_data)
(source / "prebuilt-trust.pem").chmod(0o600)
(source / "prebuilt-trust.sha256").write_text(hashlib.sha256(pub_data).hexdigest())
(source / "prebuilt-trust.sha256").chmod(0o600)
os.chown(source / "prebuilt-trust.pem", 0, 0)
os.chown(source / "prebuilt-trust.sha256", 0, 0)

# Fixture filesystems bind-mounted into the private namespace.
opt_cptr = tmp / "opt_cptr"
releases = opt_cptr / "releases"
etc_cptr = tmp / "etc_cptr"
var_lib = tmp / "var_lib"
cptr_state = var_lib / "cptr"
data_dir = cptr_state / "data"
mcp_dir = cptr_state / "mcp"
state_dir = var_lib / "cptr-oneclick"
for path, mode in ((opt_cptr, 0o755), (releases, 0o755), (etc_cptr, 0o750),
                   (var_lib, 0o755), (cptr_state, 0o750), (data_dir, 0o700),
                   (mcp_dir, 0o700), (state_dir, 0o700)):
    path.mkdir(mode=mode)
    path.chmod(mode)
uid = int(subprocess.check_output(["id", "-u", "cptr"], text=True))
gid = int(subprocess.check_output(["id", "-g", "cptr"], text=True))
for path in (etc_cptr, cptr_state):
    os.chown(path, 0, gid)
for path in (data_dir, mcp_dir):
    os.chown(path, uid, gid)
os.chown(opt_cptr, 0, 0)
os.chown(releases, 0, 0)
os.chown(var_lib, 0, 0)
os.chown(state_dir, 0, 0)

# Minimal fixture database satisfying the real offline identity verifier.
token = "T" * 64
token_path = data_dir / "oneclick-bootstrap.env"
token_path.write_text(f"CPTR_API_TOKEN={token}\n")
token_path.chmod(0o600)
os.chown(token_path, uid, gid)
db_path = data_dir / "app.db"
conn = sqlite3.connect(db_path)
conn.executescript(
    "CREATE TABLE alembic_version(version_num TEXT);"
    "INSERT INTO alembic_version VALUES ('0046');"
    "CREATE TABLE users(id INTEGER PRIMARY KEY, role TEXT);"
    "INSERT INTO users VALUES (1, 'user');"
    "CREATE TABLE auths(username TEXT, user_id INTEGER);"
    "INSERT INTO auths VALUES ('cptr-oneclick', 1);"
    "CREATE TABLE control_api_keys(user_id INTEGER, name TEXT, key_hash TEXT, scopes TEXT);"
)
scopes = json.dumps(["workspace:read", "task:read", "coding:read", "git:read"])
conn.execute("INSERT INTO control_api_keys VALUES (?,?,?,?)",
             (1, "oneclick-readonly", hashlib.sha256(token.encode()).hexdigest(), scopes))
conn.commit()
conn.close()
db_path.chmod(0o600)
os.chown(db_path, uid, gid)

# Fixture prebuilt release tree (no build-complete, authenticated via evidence).
release = releases / "fixture-prebuilt"
release.mkdir(mode=0o755)
release.chmod(0o755)
files = {
    "computer/.venv/bin/python": (0o755, b"#!/bin/sh\nexit 78\n"),
    "computer/.venv/bin/cptr": (0o755, b"#!/bin/sh\nexit 78\n"),
    "plugin/dist/server/index.js": (0o644, b"// fixture prebuilt\n"),
}
for relative, (mode, content) in files.items():
    path = release / relative
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(mode)
for path in (release, *release.rglob("*")):
    os.chown(path, 0, 0)
    path.chmod(0o755 if path.is_dir() or path.stat().st_mode & 0o111 else 0o644)

# Load the real adapter module from the fixture source copy for artifact digest.
spec = importlib.util.spec_from_file_location(
    "fixture_adapters", source / "installer-resource-adapters.py")
adapters = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapters)
artifact_digest = adapters.artifact_digest(release, 0)

pins = {}
for line in (source / "releases.env").read_text().splitlines():
    if line and not line.startswith("#"):
        key_name, value = line.split("=", 1)
        pins[key_name] = value
manifest_pins = {
    key_name.lower().removesuffix("_sha"): pins[key_name]
    for key_name in ("BACKEND_SHA", "PLUGIN_SHA", "EXTENSION_SHA")
}
platform = "ubuntu-24.04-amd64"
artifacts = [
    {"name": name, "sha256": hashlib.sha256(name.encode()).hexdigest(),
     "size": 1, "url": "https://example.invalid/" + name}
    for name in ("release.tar.gz", "sbom.json", "qualification.json")
]
raw = json.dumps({
    "version": 1,
    "platform": platform,
    "sources": manifest_pins,
    "qualified": True,
    "artifacts": artifacts,
}, sort_keys=True, separators=(",", ":")).encode()
stage_name = "prebuilt-" + hashlib.sha256(b"fixture-stage").hexdigest()[:32]
stage = state_dir / stage_name
stage.mkdir(mode=0o700)
stage.chmod(0o700)
os.chown(stage, 0, 0)
manifest_path = stage / "manifest.json"
manifest_path.write_bytes(raw)
manifest_path.chmod(0o600)
os.chown(manifest_path, 0, 0)
sig_path = stage / "manifest.sig"
subprocess.run(["/usr/bin/openssl", "dgst", "-sha256", "-sign",
                str(key), "-out", str(sig_path), str(manifest_path)],
               check=True, capture_output=True)
sig_path.chmod(0o600)
os.chown(sig_path, 0, 0)
receipt = {
    "provenance": "authenticated_prebuilt",
    "state": "prepared_unsealed",
    "requested_release": "/opt/cptr/releases/fixture-prebuilt",
    "manifest_sha256": hashlib.sha256(raw).hexdigest(),
    "artifact_digest": artifact_digest,
}
prep_path = stage / "preparation.json"
prep_path.write_text(json.dumps(receipt, sort_keys=True))
prep_path.chmod(0o600)
os.chown(prep_path, 0, 0)
evidence = state_dir / "sealed-prebuilt-fixture-prebuilt"
evidence.write_text(stage_name)
evidence.chmod(0o600)
os.chown(evidence, 0, 0)
lock = state_dir / "lock"
lock.write_bytes(b"")
lock.chmod(0o600)
os.chown(lock, 0, 0)
installer_lock = var_lib / ".cptr-installer.lock"
installer_lock.write_bytes(b"")
installer_lock.chmod(0o600)
os.chown(installer_lock, 0, 0)
(tmp / "stage-name").write_text(stage_name)
tmp.joinpath("stage-name").chmod(0o600)

def identity(path):
    info = path.lstat()
    return {"dev": int(info.st_dev), "ino": int(info.st_ino),
            "uid": int(info.st_uid), "gid": int(info.st_gid),
            "mode": int(stat.S_IMODE(info.st_mode))}

transaction = "c" * 32
rows = [
    ("etc/cptr", etc_cptr, 0, gid, 0o750),
    ("opt/cptr", opt_cptr, 0, 0, 0o755),
    ("opt/cptr/releases", releases, 0, 0, 0o755),
    ("var/lib/cptr", cptr_state, 0, gid, 0o750),
    ("var/lib/cptr/data", data_dir, uid, gid, 0o700),
    ("var/lib/cptr/mcp", mcp_dir, uid, gid, 0o700),
    ("var/lib/cptr-oneclick", state_dir, 0, 0, 0o700),
]
directories = []
for index, (target, path, owner, group, mode) in enumerate(rows):
    ident = identity(path)
    directories.append({
        "target": target,
        "staging": os.path.dirname(target) + "/." + os.path.basename(target) +
                   f".cptr-oneclick-{transaction}-{index}.stage",
        "uid": owner, "gid": group, "mode": mode,
        "state": "published", "stage_identity": ident, "identity": ident,
    })
lock_ident = identity(lock)
document = {
    "version": 1,
    "root": "/",
    "transaction": transaction,
    "phase": "committed",
    "uid": uid,
    "gid": gid,
    "group": {"name": "cptr", "gid": gid, "state": "complete"},
    "user": {"name": "cptr", "uid": uid, "gid": gid,
             "home": "/var/lib/cptr", "shell": "/usr/sbin/nologin",
             "state": "complete"},
    "directories": directories,
    "state_lock": {
        "target": "var/lib/cptr-oneclick/lock",
        "staging": f"var/lib/cptr-oneclick/.lock.cptr-oneclick-{transaction}.stage",
        "uid": 0, "gid": 0, "mode": 0o600,
        "state": "published",
        "stage_identity": lock_ident, "identity": lock_ident,
    },
}
journal = var_lib / ".cptr-oneclick-provision.json"
journal.write_text(json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n")
journal.chmod(0o600)
os.chown(journal, 0, 0)
PY

unshare --mount --propagation private bash "$0" --inside "$tmp" "$workspace"
printf 'PREBUILT_KEY_FIXTURE_ONLY=1\n'
