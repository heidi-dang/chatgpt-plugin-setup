#!/usr/bin/env bash
set -euo pipefail
# Install independently approved, digest-pinned toolchain archives.
[[ $# == 4 && "$(id -u)" == 0 ]] || exit 77
node_archive="$1"; node_sha="$2"; uv_archive="$3"; uv_sha="$4"
dest=/opt/cptr-toolchain

[[ "$(stat -c %u /opt)" == 0 && -z "$(find /opt -maxdepth 0 -perm /022 -print)" ]] || exit 65
umask 077
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${CPTR_INSTALLER_ENTRY_PID:-}" != "$$" ]]; then
  exec /usr/bin/python3 -I "$base/global-installer-lock.py" entry "$base/install-toolchain.sh" "$@"
fi
/usr/bin/python3 -I "$base/global-installer-lock.py" check
exec python3 -I "$base/toolchain-provenance.py" locked-install /opt/.cptr-toolchain.lock "$base/install-toolchain-locked.sh" "$@"
