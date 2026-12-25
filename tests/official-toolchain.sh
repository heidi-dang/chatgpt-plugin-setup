#!/usr/bin/env bash
set -euo pipefail
[[ $# == 1 && "$1" == --ephemeral-ci && "$(id -u)" == 0 && "${GITHUB_ACTIONS:-}" == true ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec unshare --mount --propagation private bash -s -- "$base" <<'INNER'
set -euo pipefail
base="$1"
# Test-only version and publisher-reported digests; not a production recommendation.
version=22.14.0
case "$(uname -m)" in
  x86_64) n=69b09dba5c8dcb05c4e4273a4340db1005abeafe3927efda2bc5b249e80437ec; u=173d95a0c32d18c896c46ba6fafbf3cf9c14ab74b033f81b76c883ef492a976b ;;
  aarch64) n=08bfbf538bad0e8cbb0269f0173cca28d705874a67a22f60b57d99dc99e30050; u=9ff6b9d4665edcdd3a88dcc73cd1eb641754deb927f14e8c62ebfde6bf4f5f5e ;;
  *) exit 65 ;;
esac
mount -t tmpfs -o mode=0755 tmpfs /opt
trap 'umount /opt' EXIT
bash "$base/oneclick/acquire-toolchain.sh" "$version" "$n" "$u"
dest=/opt/cptr-toolchain
[[ "$(timeout 20 "$dest/bin/node" --version)" == "v$version" ]]
bash "$base/oneclick/check-uv-version.sh" "$(timeout 20 "$dest/bin/uv" --version)"
python3 -I "$base/oneclick/toolchain-provenance.py" verify "$dest" "$n" "$u"
python3 -I "$base/oneclick/toolchain-provenance.py" recover "$dest" "$n" "$u"
bad="$(printf '%064d' 0)"
if python3 -I "$base/oneclick/toolchain-provenance.py" verify "$dest" "$bad" "$u"; then exit 1; fi
if python3 -I "$base/oneclick/toolchain-provenance.py" verify "$dest" "$n" "$bad"; then exit 1; fi
test -z "$(find /opt -maxdepth 1 -type d -name '.cptr-toolchain.*' -print)"
echo 'Genuine Node and UV acquisition, publication, provenance and recovery passed'
INNER
