#!/usr/bin/env bash
set -euo pipefail
# Initialize an already provisioned fresh development host. No service activation.
[[ $# == 1 ]] || { echo 'Usage: initialize-host.sh ROOT_OWNED_RELEASE' >&2; exit 64; }
[[ "$(id -u)" == 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
release="$(realpath -e -- "$1")"
[[ "$release" =~ ^/opt/cptr/releases/[a-zA-Z0-9_-]+$ ]] || exit 65
[[ -f "$release/build-complete" && -x "$release/computer/.venv/bin/python" ]] || exit 66
python3 -I "$base/host-provision-transaction.py" --verify
[[ -d /var/lib/cptr-oneclick && ! -L /var/lib/cptr-oneclick && "$(stat -c '%u:%a' /var/lib/cptr-oneclick)" == 0:700 ]] || exit 65
[[ ! -L /var/lib/cptr-oneclick/lock ]] || exit 65
exec 9>>/var/lib/cptr-oneclick/lock
flock -n 9 || exit 75
for unit in cptr-backend cptr-mcp cptr-tunnel; do
  if systemctl is-active --quiet "$unit.service"; then exit 73; fi
done
# Never execute a service-account-writable release as part of privileged setup.
[[ -z "$(find "$release" -xdev ! -type l \( ! -user root -o -perm /022 \) -print -quit)" ]] || exit 65
[[ "$(stat -c '%U:%G:%a' /var/lib/cptr/data)" == cptr:cptr:700 ]] || exit 65
[[ "$(stat -c '%U:%G:%a' /etc/cptr)" == root:cptr:750 ]] || exit 65
token=/var/lib/cptr/data/oneclick-bootstrap.env
if [[ -e "$token" || -L "$token" ]]; then
  # Resume must never create a second backend identity or replace prior credentials.
  runuser -u cptr -- python3 -I -c 'import os,re,stat,sys
fd=os.open(sys.argv[1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
s=os.fstat(fd)
if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077: raise SystemExit(65)
if not re.fullmatch(rb"CPTR_API_TOKEN=[A-Za-z0-9_-]{64}\n",os.read(fd,256)): raise SystemExit(65)' "$token"
  echo 'Existing backend identity verified; proceeding without credential rotation.'
else
  runuser -u cptr -- env CPTR_DATA_DIR=/var/lib/cptr/data "$release/computer/.venv/bin/python" -m cptr.oneclick_bootstrap --fresh --output "$token"
fi
echo 'Backend identity initialized or validated; configuration installation remains transactional.'
