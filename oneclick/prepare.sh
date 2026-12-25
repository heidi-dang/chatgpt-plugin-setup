#!/usr/bin/env bash
set -euo pipefail
# Prepare a private deployment bundle, without modifying the host.
[[ $# == 3 || $# == 4 ]] || { echo 'Usage: prepare.sh BUILT_RELEASE BACKEND_TOKEN NEW_BUNDLE [--offline-test]' >&2; exit 64; }
if [[ "$(id -u)" == 0 ]]; then
  [[ "${4:-}" == --root-local-qualification && "$3" =~ ^/opt/cptr/releases/[a-zA-Z0-9_-]+/bundle$ ]] || exit 77
else
  [[ "${4:-}" != --root-local-qualification ]] || exit 77
fi
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
release="$(realpath -e "$1")"
token="$(realpath -e "$2")"
parent="$(realpath -e "$(dirname "$3")")"
name="$(basename "$3")"
[[ "$name" =~ ^[a-zA-Z0-9_-]+$ && -O "$parent" ]] || exit 65
umask 077
[[ ! -L "$parent/.prepare.lock" ]] || exit 65
exec 9>>"$parent/.prepare.lock"
flock -n 9 || exit 75
dest="$parent/$name"
[[ ! -e "$dest" && ! -L "$dest" ]] || exit 73
tmp="$(mktemp -d "$parent/.prepare.XXXXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT
bash "$base/render-services.sh" "$release" "$tmp/units"
python3 "$base/render-mcp-env.py" "$token" "$tmp/mcp.env"
printf 'CPTR_DATA_DIR=/var/lib/cptr/data\n' > "$tmp/backend.env"
chmod 0600 "$tmp/backend.env"
if [[ "${4:-}" == --offline-test ]]; then
  python3 - "$tmp/tunnel.zip" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1], "w") as archive:
    archive.writestr("tunnel-client", "#!/bin/sh\nexit 78\n")
PY
elif [[ $# == 3 || "${4:-}" == --root-local-qualification ]]; then
  bash "$base/acquire-tunnel.sh" "$tmp/tunnel.zip"
else
  exit 64
fi
python3 "$base/extract-tunnel.py" "$tmp/tunnel.zip" "$tmp/tunnel-client"
printf '%s\n' 'UNQUALIFIED: runtime authorization and sandbox checks required' > "$tmp/STATUS"
chmod 0600 -- "$tmp/tunnel.zip" "$tmp/STATUS"
python3 "$base/bundle_integrity.py" seal "$release" "$tmp"
mv -T --no-clobber -- "$tmp" "$dest"
[[ ! -d "$tmp" ]] || exit 73
python3 "$base/bundle_integrity.py" sync "$parent"
echo "Prepared bundle: $dest (not activated)"
