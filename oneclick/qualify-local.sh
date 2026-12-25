#!/usr/bin/env bash
set -euo pipefail
# Development qualification only: activate preinstalled backend and MCP units.
# Tunnel and command execution remain outside this transaction.
[[ $# == 1 && "$1" == --qualify-local ]] || exit 64
[[ "$(id -u)" == 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 -I "$base/host-provision-transaction.py" --verify
[[ -d /var/lib/cptr-oneclick && ! -L /var/lib/cptr-oneclick && "$(stat -c '%u:%a' /var/lib/cptr-oneclick)" == 0:700 ]] || exit 65
[[ ! -L /var/lib/cptr-oneclick/lock ]] || exit 65
exec 9>>/var/lib/cptr-oneclick/lock
flock -n 9 || exit 75
units=(cptr-backend.service cptr-mcp.service)
for unit in "${units[@]}"; do
  [[ "$(systemctl show -p LoadState --value "$unit")" == loaded ]] || exit 66
  [[ "$(systemctl show -p ActiveState --value "$unit")" == inactive ]] || exit 73
  [[ "$(systemctl show -p User --value "$unit")" == cptr ]] || exit 65
done
[[ "$(stat -c '%U:%G:%a' /etc/cptr/mcp.env)" == root:cptr:640 ]] || exit 65
started=()
rollback() {
  local rc=$?
  if (( rc != 0 )); then
    for ((i=${#started[@]}-1;i>=0;i--)); do
      systemctl stop "${started[i]}" || true
    done
  fi
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
for unit in "${units[@]}"; do
  started+=("$unit")
  timeout 60 systemctl start "$unit"
done
ready=0
for ((attempt=0;attempt<12;attempt++)); do
  if timeout 15 python3 "$base/probe-mcp.py" /etc/cptr/mcp.env; then
    ready=1
    break
  fi
  sleep 2
done
(( ready == 1 )) || exit 78
for unit in "${units[@]}"; do systemctl is-active --quiet "$unit"; done
echo 'Local qualification passed; no boot enablement or tunnel activation performed.'
