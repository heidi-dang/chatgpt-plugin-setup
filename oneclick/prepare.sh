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
python3 -I - "$parent/.prepare.lock" <<'PY'
import os
import stat
import sys

fd_info = os.fstat(9)
path_info = os.lstat(sys.argv[1])
if (
    not stat.S_ISREG(fd_info.st_mode)
    or not stat.S_ISREG(path_info.st_mode)
    or fd_info.st_uid != os.geteuid()
    or fd_info.st_nlink != 1
    or (fd_info.st_dev, fd_info.st_ino) != (path_info.st_dev, path_info.st_ino)
):
    raise SystemExit("Untrusted prepare lock")
os.fchmod(9, 0o600)
os.fsync(9)
if stat.S_IMODE(os.fstat(9).st_mode) != 0o600:
    raise SystemExit("Prepare lock permissions could not be secured")
PY
dest="$parent/$name"
[[ ! -e "$dest" && ! -L "$dest" ]] || exit 73
# Stage on the destination filesystem but outside a sealed release directory
# whenever a trusted sibling parent is available. A SIGKILL must never leave a
# partial .prepare directory inside the release content binding.
staging_parent="$parent"
candidate="$(dirname -- "$parent")"
if [[ "$candidate" != "/" && -d "$candidate" && ! -L "$candidate" && -O "$candidate" && -w "$candidate" ]] \
   && [[ -z "$(find "$candidate" -maxdepth 0 -perm /022 -print)" ]] \
   && [[ "$(stat -c %d -- "$candidate")" == "$(stat -c %d -- "$parent")" ]]; then
  staging_parent="$candidate"
fi
tmp="$(mktemp -d "$staging_parent/.prepare.XXXXXXXX")"
cleanup() {
  if [[ -n "${tmp:-}" && -d "$tmp" && ! -L "$tmp" ]]; then
    rm -rf -- "$tmp"
  fi
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
backend_port=8000
mcp_port=8787
if [[ "${4:-}" == --root-local-qualification ]]; then
  # Durable port assignment must precede bundle sealing; recovery reuses it.
  python3 -I "$base/host-ports.py" allocate
  backend_port="$(python3 -I "$base/host-ports.py" get backend)"
  mcp_port="$(python3 -I "$base/host-ports.py" get mcp)"
fi
bash "$base/render-services.sh" "$release" "$tmp/units" "$backend_port"
python3 "$base/render-mcp-env.py" "$token" "$tmp/mcp.env" "$backend_port" "$mcp_port"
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
