#!/usr/bin/env bash
set -euo pipefail
# Fetch exact official versions using independently approved SHA256 values.
[[ $# == 3 && "$1" =~ ^22\.[0-9]+\.[0-9]+$ && "$2" =~ ^[a-f0-9]{64}$ && "$3" =~ ^[a-f0-9]{64}$ ]] || exit 64
[[ "$(id -u)" == 0 ]] || exit 77
case "$(uname -m)" in
  x86_64) node_arch=x64; uv_arch=x86_64 ;;
  aarch64) node_arch=arm64; uv_arch=aarch64 ;;
  *) exit 65 ;;
esac
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${CPTR_INSTALLER_ENTRY_PID:-}" != "$$" ]]; then
  exec /usr/bin/python3 -I "$base/global-installer-lock.py" entry "$base/acquire-toolchain.sh" "$@"
fi
/usr/bin/python3 -I "$base/global-installer-lock.py" check
umask 077
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
fetch() {
  curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 300 --max-filesize 200000000 --output "$2" "$1"
}
fetch "https://nodejs.org/dist/v$1/node-v$1-linux-$node_arch.tar.xz" "$tmp/node.tar.xz"
fetch "https://github.com/astral-sh/uv/releases/download/0.12.10/uv-$uv_arch-unknown-linux-gnu.tar.gz" "$tmp/uv.tar.gz"
bash "$base/install-toolchain.sh" "$tmp/node.tar.xz" "$2" "$tmp/uv.tar.gz" "$3"
