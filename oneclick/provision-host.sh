#!/usr/bin/env bash
set -euo pipefail
# Fresh-host provisioning only. Does not activate services.
[[ $# == 1 && "$1" == --fresh-development-host ]] || exit 64
[[ "$(id -u)" == 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bash "$base/preflight.sh"
state=/var/lib/cptr-oneclick
if [[ ! -e "$state" && ! -L "$state" ]]; then
  mkdir -m 0700 "$state" || exit 75
fi
[[ -d "$state" && ! -L "$state" && "$(stat -c '%u:%a' "$state")" == 0:700 ]] || exit 65
[[ ! -L "$state/lock" ]] || exit 65
umask 077
exec 9>>"$state/lock"
flock -n 9 || exit 75
for path in /etc/cptr /var/lib/cptr /opt/cptr; do
  [[ ! -e "$path" && ! -L "$path" ]] || { echo "Existing CPTR path: $path" >&2; exit 73; }
done
if getent passwd cptr >/dev/null || getent group cptr >/dev/null; then
  echo 'Existing CPTR account; refusing fresh provisioning' >&2
  exit 73
fi
created=()
account=0
group=0
rollback() {
  local rc=$?
  if (( rc != 0 )); then
    for ((i=${#created[@]}-1;i>=0;i--)); do
      rmdir -- "${created[i]}" || true
    done
    if (( account )); then userdel cptr || true; fi
    if (( group )); then groupdel cptr || true; fi
  fi
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
groupadd --system cptr
group=1
useradd --system --gid cptr --home-dir /var/lib/cptr --no-create-home --shell /usr/sbin/nologin cptr
account=1
make_dir() {
  mkdir -m "$2" -- "$1"
  created+=("$1")
  chown "$3" "$1"
}
make_dir /etc/cptr 0750 root:cptr
make_dir /opt/cptr 0755 root:root
make_dir /opt/cptr/releases 0755 root:root
make_dir /var/lib/cptr 0750 root:cptr
make_dir /var/lib/cptr/data 0700 cptr:cptr
make_dir /var/lib/cptr/mcp 0700 cptr:cptr
echo 'Fresh host directories prepared; no services activated.'
