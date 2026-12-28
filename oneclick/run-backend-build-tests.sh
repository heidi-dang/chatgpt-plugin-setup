#!/usr/bin/env bash
set -euo pipefail
# Keep transient test databases out of the immutable release; a bounded private
# tmpfs is preferred to avoid heavy SQLite journal I/O during source builds.
[[ $# == 1 && "$(id -u)" != 0 ]] || exit 77
repo="$(realpath -e -- "$1")"
[[ -d "$repo" && -x "$repo/.venv/bin/python" ]] || exit 65
scratch_parent=/tmp
if [[ -d /dev/shm && -w /dev/shm && ! -L /dev/shm ]] &&
   [[ "$(stat -c '%u:%a' /dev/shm)" == 0:1777 && "$(stat -f -c '%T' /dev/shm)" == tmpfs ]] &&
   [[ "$(df -Pk /dev/shm | awk 'NR==2 {print $4}')" -ge 262144 ]]; then
  scratch_parent=/dev/shm
fi
umask 077
scratch="$(mktemp -d "$scratch_parent/cptr-build-tests.XXXXXXXX")"
identity="$(stat -c '%d:%i:%u:%a' -- "$scratch")"
finish() {
  local rc=$?
  trap - EXIT
  if (( rc == 0 )); then
    if [[ -d "$scratch" && ! -L "$scratch" && "$(stat -c '%d:%i:%u:%a' -- "$scratch")" == "$identity" ]]; then
      rm -rf -- "$scratch" || rc=$?
    else
      echo 'Build test scratch identity changed; retained for review.' >&2
      rc=73
    fi
  else
    printf 'Failed build test scratch retained: %s\n' "$scratch" >&2
  fi
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# Serial remains the default. Opt in only after qualifying shard isolation
# and the exact collected node-ID union for the candidate source tuple.
shards="${CPTR_BACKEND_TEST_SHARDS:-1}"
case "$shards" in
  1) ;;
  2|3|4)
    /usr/bin/python3 -IB "$(dirname "$(realpath -e -- "$0")")/backend-test-shards.py" launch "$repo" "$scratch" "$shards"
    exit 0
    ;;
  *) echo 'CPTR_BACKEND_TEST_SHARDS must be 1–4' >&2; exit 64 ;;
esac
mkdir -m 0700 "$scratch/data"
export TMPDIR="$scratch" CPTR_DATA_DIR="$scratch/data" PYTHONDONTWRITEBYTECODE=1
cd "$repo"
.venv/bin/python -c 'import asyncio; from cptr.utils.db import init_db, close_db; exec("async def main():\n await init_db()\n await close_db()"); asyncio.run(main())'
.venv/bin/python -m pytest -q -W error::pytest.PytestUnhandledThreadExceptionWarning
