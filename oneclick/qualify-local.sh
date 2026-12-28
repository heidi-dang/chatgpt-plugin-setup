#!/usr/bin/env bash
set -euo pipefail
# Development qualification only: activate preinstalled backend and MCP units.
# Tunnel and command execution remain outside this transaction.
[[ $# == 1 && "$1" == --qualify-local ]] || exit 64
[[ "$(id -u)" == 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${CPTR_INSTALLER_ENTRY_PID:-}" != "$$" ]]; then
  exec /usr/bin/python3 -I "$base/global-installer-lock.py" entry "$base/qualify-local.sh" "$@"
fi
/usr/bin/python3 -I "$base/global-installer-lock.py" check
python3 -I "$base/host-provision-transaction.py" --verify
[[ -d /var/lib/cptr-oneclick && ! -L /var/lib/cptr-oneclick && "$(stat -c '%u:%a' /var/lib/cptr-oneclick)" == 0:700 ]] || {
  echo 'Host state directory is not root-owned mode 0700' >&2
  exit 65
}
[[ ! -L /var/lib/cptr-oneclick/lock ]] || {
  echo 'Host state lock must not be a symlink' >&2
  exit 65
}
exec 9>>/var/lib/cptr-oneclick/lock
flock -n 9 || exit 75
units=(cptr-backend.service cptr-mcp.service)
for unit in "${units[@]}"; do
  load_state="$(systemctl show -p LoadState --value "$unit")"
  [[ "$load_state" == loaded ]] || { echo "Unit $unit is not loaded (state=$load_state)" >&2; exit 66; }
  active_state="$(systemctl show -p ActiveState --value "$unit")"
  [[ "$active_state" == inactive ]] || { echo "Unit $unit is not inactive (state=$active_state)" >&2; exit 73; }
  service_user="$(systemctl show -p User --value "$unit")"
  [[ "$service_user" == cptr ]] || { echo "Unit $unit has unexpected service user '${service_user:-<empty>}'" >&2; exit 65; }
done
mcp_env_identity="$(stat -c '%U:%G:%a' /etc/cptr/mcp.env)"
[[ "$mcp_env_identity" == root:cptr:640 ]] || {
  echo "MCP environment must be root:cptr mode 0640 (found $mcp_env_identity)" >&2
  exit 65
}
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
