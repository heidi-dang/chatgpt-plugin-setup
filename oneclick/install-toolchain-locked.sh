#!/usr/bin/env bash
set -euo pipefail
# Install independently approved, digest-pinned toolchain archives.
[[ ( $# == 4 || $# == 5 ) && "$(id -u)" == 0 ]] || exit 77
node_archive="$1"; node_sha="$2"; uv_archive="$3"; uv_sha="$4"
[[ "$node_sha" =~ ^[a-f0-9]{64}$ && "$uv_sha" =~ ^[a-f0-9]{64}$ ]] || exit 65
dest=/opt/cptr-toolchain
if [[ $# == 5 ]]; then
  [[ "$5" == "/opt/cptr-toolchain-candidate-${node_sha:0:16}-${uv_sha:0:16}" ]] || exit 65
  dest="$5"
fi

[[ "$(stat -c %u /opt)" == 0 && -z "$(find /opt -maxdepth 0 -perm /022 -print)" ]] || exit 65
umask 077
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 -I "$base/toolchain-provenance.py" check-lock /opt/.cptr-toolchain.lock "$CPTR_TOOLCHAIN_LOCK_FD"
[[ ! -e "$dest" && ! -L "$dest" ]] || exit 73
tmp="$(mktemp -d /opt/.cptr-toolchain.XXXXXXXX)"
stage_identity="$(stat -c '%d:%i' -- "$tmp")"
# Report success only after durable, identity-checked staging cleanup.
# Preserve the original failure status if cleanup also fails.
finish() {
  local rc="$1" cleanup_rc=0
  trap - EXIT
  python3 -I "$base/cleanup-toolchain-staging.py" "$tmp" "$stage_identity" || cleanup_rc=$?
  if (( cleanup_rc != 0 )); then
    echo 'Toolchain staging cleanup or parent fsync failed' >&2
    if (( rc == 0 )); then rc="$cleanup_rc"; fi
  fi
  if (( rc == 0 )); then
    echo "Verified toolchain installed at $dest; add its bin directory to PATH."
  fi
  exit "$rc"
}
trap 'finish $?' EXIT
bash "$base/verify-client.sh" "$node_archive" "$node_sha" "$tmp/node.tar.xz"
bash "$base/verify-client.sh" "$uv_archive" "$uv_sha" "$tmp/uv.tar.gz"
python3 -I "$base/extract-toolchain.py" "$tmp/node.tar.xz" "$tmp/uv.tar.gz" "$tmp/tree"
[[ "$("$tmp/tree/bin/node" -p 'process.versions.node.split(".")[0]')" == 22 ]] || exit 65
uv_version="$("$tmp/tree/bin/uv" --version)"
bash "$base/check-uv-version.sh" "$uv_version"
chmod -R a+rX,go-w "$tmp/tree"
python3 -I "$base/toolchain-provenance.py" seal "$tmp/tree" "$node_sha" "$uv_sha"
python3 -I "$base/toolchain-provenance.py" publish "$tmp/tree" "$dest"
