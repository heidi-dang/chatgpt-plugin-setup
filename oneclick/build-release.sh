#!/usr/bin/env bash
set -euo pipefail
# Supervise the complete build in one process group; never activate it.
[[ $# == 2 ]] || { echo 'Usage: build-release.sh STAGING_DIRECTORY RELEASE_MANIFEST' >&2; exit 64; }
[[ "$(id -u)" != 0 ]] || exit 77
# Reject symlink components before canonicalization, including dangling links.
stage="$(python3 -I -c 'import os,sys,stat; from pathlib import Path
p=Path(os.path.abspath(sys.argv[1]))
if any(x.is_symlink() for x in (p,*p.parents)): sys.exit(73)
for parent in p.parents:
    st=parent.stat()
    if st.st_uid not in (0,os.getuid()) or (st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX): sys.exit(73)
print(p)' "$1")"
helpers="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ ! -e "$stage" ]] || exit 73
command -v python3 >/dev/null || exit 69
supervisor=
interrupt() {
  local rc="$1"
  trap '' TERM INT
  if [[ -n "$supervisor" ]]; then
    kill -TERM "$supervisor" 2>/dev/null || true
    wait "$supervisor" || true
  fi
  exit "$rc"
}
trap 'interrupt 143' TERM
trap 'interrupt 130' INT
python3 -I "$helpers/supervise-build.py" --wrapper-pid "$$" "$stage.status.json" 14400 bash "$helpers/build-release-worker.sh" "$stage" "$2" &
supervisor=$!
wait "$supervisor"

python3 -I "$helpers/publish-build.py" "$stage"
echo 'Staged build complete; activation requires separate qualification.'
