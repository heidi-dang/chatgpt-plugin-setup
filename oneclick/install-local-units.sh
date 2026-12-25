#!/usr/bin/env bash
set -euo pipefail
# Install only the local qualification units from a root-controlled bundle.
[[ $# == 1 && "$(id -u)" == 0 ]] || exit 77
bundle="$(realpath -e -- "$1")"
[[ "$bundle" =~ ^/opt/cptr/releases/[a-zA-Z0-9_-]+/bundle$ ]] || exit 65
[[ -z "$(find "$bundle" -xdev \( -type l -o ! -user root -o -perm /022 \) -print -quit)" ]] || exit 65
exec 9>/run/lock/cptr-oneclick.lock
flock -n 9 || exit 75
units=(cptr-backend.service cptr-mcp.service)
for unit in "${units[@]}"; do
  [[ -f "$bundle/units/$unit" ]] || exit 66
  [[ "$(systemctl show -p LoadState --value "$unit")" == not-found ]] || exit 73
  [[ ! -e "/etc/systemd/system/$unit" && ! -L "/etc/systemd/system/$unit" ]] || exit 73
done
[[ ! -e /etc/cptr/mcp.env && ! -L /etc/cptr/mcp.env ]] || exit 73
[[ -f "$bundle/mcp.env" ]] || exit 66
systemd-analyze verify "$bundle/units/cptr-backend.service" "$bundle/units/cptr-mcp.service"
created=()
rollback() {
  local rc=$?
  if (( rc != 0 )); then
    for ((i=${#created[@]}-1;i>=0;i--)); do rm -f -- "${created[i]}"; done
    systemctl daemon-reload || true
  fi
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
copy_new() {
  (umask 077; set -o noclobber; cat "$1" > "$2")
  created+=("$2")
  chown "$3" "$2"
  chmod "$4" "$2"
}
copy_new "$bundle/mcp.env" /etc/cptr/mcp.env root:cptr 0640
for unit in "${units[@]}"; do
  copy_new "$bundle/units/$unit" "/etc/systemd/system/$unit" root:root 0644
done
systemctl daemon-reload
echo 'Local units installed, not started or enabled.'
