#!/usr/bin/env bash
set -euo pipefail
# Qualification only: never install or activate a service.
[[ "$(id -u)" != 0 ]] || exit 77
arch="$(uname -m)"
case "$arch" in
  x86_64) digest=173d95a0c32d18c896c46ba6fafbf3cf9c14ab74b033f81b76c883ef492a976b ;;
  aarch64) digest=9ff6b9d4665edcdd3a88dcc73cd1eb641754deb927f14e8c62ebfde6bf4f5f5e ;;
  *) exit 65 ;;
esac
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
umask 077
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 300 --max-filesize 200000000 --output "$tmp/uv.tar.gz" https://github.com/astral-sh/uv/releases/download/0.12.10/uv-$arch-unknown-linux-gnu.tar.gz
bash "$base/oneclick/verify-client.sh" "$tmp/uv.tar.gz" "$digest" "$tmp/verified.tar.gz"
mkdir "$tmp/tree"
python3 -I - "$base/oneclick/extract-toolchain.py" "$tmp/verified.tar.gz" "$tmp/tree" <<'PY'
import runpy, sys
from pathlib import Path
extract = runpy.run_path(sys.argv[1])["extract"]
extract(sys.argv[2], Path(sys.argv[3]), {"uv", "uvx"})
PY
version="$(timeout 20 "$tmp/tree/bin/uv" --version)"
printf 'Official UV SHA256: %s\nOfficial UV version: %s\n' "$digest" "$version"
bash "$base/oneclick/check-uv-version.sh" "$version"
echo 'Official pinned UV acquisition, extraction and strict version check passed'
