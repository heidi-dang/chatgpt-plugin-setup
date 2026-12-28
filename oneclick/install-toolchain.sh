#!/usr/bin/env bash
set -euo pipefail
# Install independently approved, digest-pinned toolchain archives.
[[ ( $# == 4 || $# == 5 ) && "$(id -u)" == 0 ]] || exit 77
node_archive="$1"; node_sha="$2"; uv_archive="$3"; uv_sha="$4"
[[ "$node_sha" =~ ^[a-f0-9]{64}$ && "$uv_sha" =~ ^[a-f0-9]{64}$ ]] || exit 65
dest=/opt/cptr-toolchain
if [[ $# == 5 ]]; then
  # Explicitly stage a separate complete candidate, never overwrite live.
  [[ "$5" == "/opt/cptr-toolchain-candidate-${node_sha:0:16}-${uv_sha:0:16}" ]] || exit 65
fi

[[ "$(stat -c %u /opt)" == 0 && -z "$(find /opt -maxdepth 0 -perm /022 -print)" ]] || exit 65
umask 077
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${CPTR_INSTALLER_ENTRY_PID:-}" != "$$" ]]; then
  exec /usr/bin/python3 -I "$base/global-installer-lock.py" entry "$base/install-toolchain.sh" "$@"
fi
/usr/bin/python3 -I "$base/global-installer-lock.py" check
exec python3 -I "$base/toolchain-provenance.py" locked-install /opt/.cptr-toolchain.lock "$base/install-toolchain-locked.sh" "$@"
