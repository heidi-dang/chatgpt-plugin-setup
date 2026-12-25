#!/usr/bin/env bash
set -euo pipefail
# Explicit development-host dependency provisioning. No third-party apt repositories.
[[ $# == 1 && "$1" == --fresh-development-host && "$(id -u)" == 0 ]] || exit 77
. /etc/os-release
[[ "$ID" == ubuntu && ( "$VERSION_ID" == 22.04 || "$VERSION_ID" == 24.04 ) ]] || exit 65
for path in /etc/cptr /var/lib/cptr /opt/cptr; do
  [[ ! -e "$path" && ! -L "$path" ]] || exit 73
done
# Require a separately provisioned Node 22 rather than executing an unverified remote bootstrap.
[[ -x /usr/bin/node ]] && [[ "$(/usr/bin/node -p 'process.versions.node.split(".")[0]')" == 22 ]] || {
  echo 'Node 22 at /usr/bin/node required before dependency provisioning' >&2
  exit 69
}
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl git python3 python3-venv build-essential pkg-config libssl-dev libffi-dev unzip util-linux
for cmd in git curl python3 flock npm; do command -v "$cmd" >/dev/null || exit 69; done
echo 'Ubuntu base dependencies installed; pinned uv and Node toolchain qualification remain separate.'
