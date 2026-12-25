#!/usr/bin/env bash
set -euo pipefail
# Prepare a private deployment bundle, without modifying the host.
[[ $# == 3 ]] || { echo 'Usage: prepare.sh BUILT_RELEASE BACKEND_TOKEN NEW_BUNDLE' >&2; exit 64; }
[[ "$(id -u)" != 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
release="$(realpath -e "$1")"
token="$(realpath -e "$2")"
parent="$(realpath -e "$(dirname "$3")")"
name="$(basename "$3")"
[[ "$name" =~ ^[a-zA-Z0-9_-]+$ && -O "$parent" ]] || exit 65
umask 077
exec 9>"$parent/.prepare.lock"
flock -n 9 || exit 75
dest="$parent/$name"
[[ ! -e "$dest" && ! -L "$dest" ]] || exit 73
tmp="$(mktemp -d "$parent/.prepare.XXXXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT
bash "$base/render-services.sh" "$release" "$tmp/units"
python3 "$base/render-mcp-env.py" "$token" "$tmp/mcp.env"
bash "$base/acquire-tunnel.sh" "$tmp/tunnel.zip"
python3 "$base/extract-tunnel.py" "$tmp/tunnel.zip" "$tmp/tunnel-client"
printf '%s\n' 'UNQUALIFIED: runtime authorization and sandbox checks required' > "$tmp/STATUS"
mv -T -- "$tmp" "$dest"
echo "Prepared bundle: $dest (not activated)"
