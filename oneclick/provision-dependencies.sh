#!/usr/bin/env bash
set -euo pipefail
# Explicit development-host dependency provisioning. No third-party apt repositories.
[[ $# == 1 && ( "$1" == --fresh-development-host || "$1" == --existing-ubuntu-host ) && "$(id -u)" == 0 ]] || exit 77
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
# Already installed packages are never reinstalled, upgraded or restarted.
packages=(ca-certificates curl git python3 python3-venv build-essential pkg-config libssl-dev libffi-dev unzip util-linux openjdk-17-jdk-headless)
missing=()
for package in "${packages[@]}"; do
  if ! dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -qx 'install ok installed'; then
    missing+=("$package")
  fi
done
if (( ${#missing[@]} > 0 )); then
  # Reject any solver action that would remove or upgrade installed packages.
  simulation="$(apt-get -s install --no-install-recommends --no-remove "${missing[@]}")" || exit 73
  if grep -Eq '^Remv ' <<<"$simulation"; then
    echo 'Refusing dependency installation requiring removal' >&2; exit 73
  fi
  while read -r kind package rest; do
    [[ "$kind" == Inst ]] || continue
    if dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -qx 'install ok installed'; then
      echo "Refusing upgrade of existing package: $package" >&2; exit 73
    fi
  done <<<"$simulation"
  export DEBIAN_FRONTEND=noninteractive
  apt-get install -y --no-install-recommends --no-remove "${missing[@]}"
fi
for cmd in git curl python3 flock; do command -v "$cmd" >/dev/null || exit 69; done
echo 'Ubuntu prerequisites verified; existing installed packages preserved.'
