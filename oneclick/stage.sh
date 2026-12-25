#!/usr/bin/env bash
set -euo pipefail
# Staging only: no service activation, credentials or host configuration changes.
[[ $# == 2 ]] || exit 64
[[ "$(id -u)" != 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(realpath -e -- "$1")"
manifest="$(realpath -e -- "$2")"
umask 077
[[ -O "$root" && ! -L "$1" ]] || exit 77
exec 9>"$root/.oneclick.lock"
flock -n 9 || { echo 'Another staging operation is active' >&2; exit 75; }
stage="$(mktemp -d "$root/release.XXXXXXXX")"
rmdir -- "$stage"
journal="$root/staging.log"
printf '%s START %s\n' "$(date -u +%FT%TZ)" "$stage" >>"$journal"
finish() {
  rc=$?
  if (( rc != 0 )); then
    printf '%s FAILED %s\n' "$(date -u +%FT%TZ)" "$stage" >>"$journal"
    echo "Failed staging retained for inspection: $stage" >&2
  fi
}
trap finish EXIT
bash "$base/build-release.sh" "$stage" "$manifest"
printf '%s BUILT %s\n' "$(date -u +%FT%TZ)" "$stage" >>"$journal"
printf 'Staged release: %s\n' "$stage"
