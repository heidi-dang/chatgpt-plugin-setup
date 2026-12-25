#!/usr/bin/env bash
set -euo pipefail
# Install independently approved, digest-pinned toolchain archives.
[[ $# == 4 && "$(id -u)" == 0 ]] || exit 77
node_archive="$1"; node_sha="$2"; uv_archive="$3"; uv_sha="$4"
dest=/opt/cptr-toolchain

[[ "$(stat -c %u /opt)" == 0 && -z "$(find /opt -maxdepth 0 -perm /022 -print)" ]] || exit 65
umask 077
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ ! -L /opt/.cptr-toolchain.lock ]] || exit 65
exec 8>>/opt/.cptr-toolchain.lock
[[ "$(stat -c '%u:%a:%h' /opt/.cptr-toolchain.lock)" == 0:600:1 && -f /opt/.cptr-toolchain.lock ]] || exit 65
flock -n 8 || exit 75
[[ ! -e "$dest" && ! -L "$dest" ]] || exit 73
tmp="$(mktemp -d /opt/.cptr-toolchain.XXXXXXXX)"
trap 'rm -rf -- "$tmp"' EXIT
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bash "$base/verify-client.sh" "$node_archive" "$node_sha" "$tmp/node.tar.xz"
bash "$base/verify-client.sh" "$uv_archive" "$uv_sha" "$tmp/uv.tar.gz"
python3 -I "$base/extract-toolchain.py" "$tmp/node.tar.xz" "$tmp/uv.tar.gz" "$tmp/tree"
[[ "$("$tmp/tree/bin/node" -p 'process.versions.node.split(".")[0]')" == 22 ]] || exit 65
[[ "$("$tmp/tree/bin/uv" --version)" == 'uv 0.12.10'* ]] || exit 65
chmod -R a+rX,go-w "$tmp/tree"
python3 -I "$base/toolchain-provenance.py" seal "$tmp/tree" "$node_sha" "$uv_sha"
mv -T --no-clobber "$tmp/tree" "$dest"
[[ ! -e "$tmp/tree" ]] || exit 73
python3 -I "$base/toolchain-provenance.py" sync /opt
echo 'Verified toolchain installed at /opt/cptr-toolchain; add its bin directory to PATH.'
