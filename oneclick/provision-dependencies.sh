#!/usr/bin/env bash
set -euo pipefail
# Explicit development-host dependency provisioning. No third-party apt repositories.
[[ $# == 1 && "$1" == --fresh-development-host && "$(id -u)" == 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${CPTR_INSTALLER_ENTRY_PID:-}" != "$$" ]]; then
  exec /usr/bin/python3 -I "$base/global-installer-lock.py" entry "$base/provision-dependencies.sh" "$@"
fi
/usr/bin/python3 -I "$base/global-installer-lock.py" check
. /etc/os-release
[[ "$ID" == ubuntu && ( "$VERSION_ID" == 22.04 || "$VERSION_ID" == 24.04 ) ]] || exit 65
for path in /etc/cptr /var/lib/cptr /opt/cptr; do
  [[ ! -e "$path" && ! -L "$path" ]] || exit 73
done
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl git python3 python3-venv build-essential pkg-config libssl-dev libffi-dev unzip util-linux
for cmd in git curl python3 flock; do command -v "$cmd" >/dev/null || exit 69; done
echo 'Ubuntu base dependencies installed; toolchain qualification remains separate.'
