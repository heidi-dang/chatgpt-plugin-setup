#!/usr/bin/env bash
set -euo pipefail
# Only disposable GitHub-hosted runners. Isolate /opt in a private mount namespace.
[[ $# == 1 && "$1" == --ephemeral-ci && "$(id -u)" == 0 && "${GITHUB_ACTIONS:-}" == true ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec unshare --mount --propagation private bash -s -- "$base" <<'INNER'
set -euo pipefail
base="$1"
tmp="$(mktemp -d /tmp/cptr-toolchain-test.XXXXXXXX)"
private_opt_owned=0
# Never recursively delete fixtures while an unexpected mount remains below them.
# This matters if an inner failure or SIGKILL skips a nested mount's normal teardown.
fixture_mounts_clear() {
  local targets
  # findmnt --raw escapes unsafe characters; use a fixed safe fixture prefix.
  targets="$(findmnt -rn -o TARGET)" || return 1
  [[ -n "$targets" ]] || return 1
  awk -v root="$tmp" '
    $0 == root || index($0, root "/") == 1 { found=1 }
    END { exit found ? 1 : 0 }
  ' <<<"$targets"
}
cleanup() {
  local rc=$? safe=1
  trap - EXIT
  if (( private_opt_owned )); then umount /opt || safe=0; fi
  if ! fixture_mounts_clear; then safe=0; fi
  if (( safe )); then
    rm -rf -- "$tmp" || rc=1
  else
    echo 'Fixture mount remains or private /opt unmount failed; refusing recursive cleanup' >&2
    rc=1
  fi
  exit "$rc"
}
trap cleanup EXIT
# Isolated subprocess verifies cleanup does not delete a nested mount or its data.
# The fixture is entirely beneath tmp; outer namespace remains unchanged.
test_cleanup_failure_injection() {
  local case_dir="$tmp/cleanup-injection" rc=0
  mkdir -p "$case_dir/source" "$case_dir/mounted"
  printf 'keep\n' > "$case_dir/source/sentinel"
  mount --bind "$case_dir/source" "$case_dir/mounted"
  if ( tmp="$case_dir" private_opt_owned=0; cleanup ) 2>"$tmp/cleanup-diagnostic"; then
    rc=0
  else
    rc=$?
  fi
  test "$rc" -ne 0
  test "$(cat "$case_dir/mounted/sentinel")" = keep
  grep -q 'refusing recursive cleanup' "$tmp/cleanup-diagnostic"
  umount "$case_dir/mounted"
  test "$(cat "$case_dir/source/sentinel")" = keep
  rm -rf -- "$case_dir"
}
test_cleanup_failure_injection
# A failed enumeration must never be interpreted as an empty mount table.
test_enumeration_failure() {
  local case_dir="$tmp/enumeration-injection"
  mkdir "$case_dir"
  printf 'keep\n' > "$case_dir/sentinel"
  if ( tmp="$case_dir" private_opt_owned=0
       findmnt() { printf '/\n'; return 2; }
       cleanup
     ) 2>"$tmp/enumeration-diagnostic"; then
    echo 'Unexpected cleanup success after enumeration failure' >&2
    exit 1
  fi
  test "$(cat "$case_dir/sentinel")" = keep
  grep -q 'refusing recursive cleanup' "$tmp/enumeration-diagnostic"
  rm -rf -- "$case_dir"
}
test_enumeration_failure
mount -t tmpfs -o mode=0755 tmpfs /opt
private_opt_owned=1
arch="$(uname -m)"
case "$arch" in
  x86_64) foreign_arch=aarch64 ;;
  aarch64) foreign_arch=x86_64 ;;
  *) exit 65 ;;
esac
mkdir -p "$tmp/node/root/bin" "$tmp/uv/root"
cat >"$tmp/node/root/bin/node" <<'NODE'
#!/bin/sh
case "$2" in
  *split*) echo 22 ;;
  *) echo 22.1.0 ;;
esac
NODE
printf '#!/bin/sh\necho uv 0.12.10\n' >"$tmp/uv/root/uv"
chmod 755 "$tmp/node/root/bin/node" "$tmp/uv/root/uv"
tar -C "$tmp/node" -cJf "$tmp/node.tar.xz" root
tar -C "$tmp/uv" -czf "$tmp/uv.tar.gz" root
n="$(sha256sum "$tmp/node.tar.xz" | cut -d' ' -f1)"
u="$(sha256sum "$tmp/uv.tar.gz" | cut -d' ' -f1)"
bad="$(printf '%064d' 0)"
install_fixture() {
  bash "$base/oneclick/install-toolchain.sh" "$tmp/node.tar.xz" "$1" "$tmp/uv.tar.gz" "$u"
}
verify() {
  python3 -I "$base/oneclick/toolchain-provenance.py" verify /opt/cptr-toolchain "$1" "$u"
}
reject() {
  if "$@"; then echo 'Unexpected success' >&2; exit 1; fi
}
reject install_fixture "$bad"
test ! -e /opt/cptr-toolchain
printf '#!/bin/sh\necho uv 0.12.10-unapproved\n' >"$tmp/uv/root/uv"
tar -C "$tmp/uv" -czf "$tmp/uv.tar.gz" root
u="$(sha256sum "$tmp/uv.tar.gz" | cut -d' ' -f1)"
reject install_fixture "$n"
test ! -e /opt/cptr-toolchain
for invalid in "uv 0.12.11 ($arch-unknown-linux-gnu)" "uv 0.12.10 ($foreign_arch-unknown-linux-gnu)" "uv 0.12.10 ($arch-unknown-linux-musl)" "uv 0.12.10 ($arch-unknown-linux-gnu) extra"; do
  printf '#!/bin/sh\nprintf "%%s\\n" "%s"\n' "$invalid" >"$tmp/uv/root/uv"
  tar -C "$tmp/uv" -czf "$tmp/uv.tar.gz" root
  u="$(sha256sum "$tmp/uv.tar.gz" | cut -d' ' -f1)"
  reject install_fixture "$n"
  test ! -e /opt/cptr-toolchain
done
printf '#!/bin/sh\nprintf "%%s\\n" "%s"\n' "uv 0.12.10 ($arch-unknown-linux-gnu)" >"$tmp/uv/root/uv"
tar -C "$tmp/uv" -czf "$tmp/uv.tar.gz" root
u="$(sha256sum "$tmp/uv.tar.gz" | cut -d' ' -f1)"
test ! -e /opt/cptr-toolchain
mkdir /opt/cptr-toolchain
reject install_fixture "$n"
reject verify "$n"
rmdir /opt/cptr-toolchain
# Hold the actual publication lock in a separate process.
python3 - "$base" "$tmp" <<'PY' &
import fcntl, os, pathlib, sys, time
fd = os.open("/opt/.cptr-toolchain.lock", os.O_CREAT | os.O_RDWR, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
pathlib.Path(sys.argv[2], "locked").touch()
deadline = time.monotonic() + 15
while not pathlib.Path(sys.argv[2], "release").exists():
    if time.monotonic() > deadline:
        raise SystemExit("lock fixture timed out")
    time.sleep(.05)
os.close(fd)
PY
holder=$!
for i in $(seq 1 100); do [[ ! -e "$tmp/locked" ]] || break; sleep .05; done
test -e "$tmp/locked"
rc=0
install_fixture "$n" || rc=$?
touch "$tmp/release"
wait "$holder"
test "$rc" -ne 0
test ! -e /opt/cptr-toolchain
# Actual installer trap: inject parent fsync failure after successful publication.
# Verified tree may exist, but no success line may precede the failed cleanup.
mkdir -p "$tmp/hooks"
cat >"$tmp/hooks/cleanup-fsync.py" <<'PY'
import os, runpy, sys
original = os.fsync
def fail_parent(fd):
    if os.readlink("/proc/self/fd/" + str(fd)) == "/opt":
        raise OSError("injected staging cleanup parent fsync failure")
    return original(fd)
os.fsync = fail_parent
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
PY
cat >"$tmp/hooks/python3" <<'HOOK'
#!/bin/bash
set -eu
if [[ "${1:-}" == -I && "${2:-}" == */cleanup-toolchain-staging.py ]]; then
  if [[ "${CPTR_TEST_CLEANUP_FSYNC:-}" == 1 ]]; then
    exec /usr/bin/python3 -I "$(dirname "$0")/cleanup-fsync.py" "${@:2}"
  fi
  /usr/bin/python3 "$@"
  echo CPTR_CLEANUP_FINISHED
elif [[ "${CPTR_TEST_SEAL_FAIL:-}" == 1 && "${3:-}" == seal ]]; then
  exit 65
else
  exec /usr/bin/python3 "$@"
fi
HOOK
chmod 755 "$tmp/hooks/python3"
rc=0
PATH="$tmp/hooks:$PATH" CPTR_TEST_CLEANUP_FSYNC=1 install_fixture "$n" >"$tmp/cleanup-sync-output" 2>"$tmp/cleanup-sync-error" || rc=$?
test "$rc" -ne 0
! grep -q 'Verified toolchain installed' "$tmp/cleanup-sync-output"
grep -q 'Toolchain staging cleanup or parent fsync failed' "$tmp/cleanup-sync-error"
verify "$n"
# The published tree is synthetic and private to this CI mount namespace.
rm -rf -- /opt/cptr-toolchain
rc=0
PATH="$tmp/hooks:$PATH" CPTR_TEST_CLEANUP_FSYNC=1 CPTR_TEST_SEAL_FAIL=1 install_fixture "$n" >"$tmp/cleanup-prior-output" 2>"$tmp/cleanup-prior-error" || rc=$?
test "$rc" -eq 65
test ! -e /opt/cptr-toolchain
! grep -q 'Verified toolchain installed' "$tmp/cleanup-prior-output"
# A normal install must log completion of cleanup before its success notice.
PATH="$tmp/hooks:$PATH" install_fixture "$n" >"$tmp/cleanup-order-output"
test "$(tail -n 2 "$tmp/cleanup-order-output" | head -n 1)" = CPTR_CLEANUP_FINISHED
test "$(tail -n 1 "$tmp/cleanup-order-output")" = 'Verified toolchain installed at /opt/cptr-toolchain; add its bin directory to PATH.'
verify "$n"
rm -rf -- /opt/cptr-toolchain
echo 'Staging cleanup fsync failure, original status and delayed success tested'
# Reuse the owned fixture hooks directory created by cleanup fault injection.
# Inject SIGKILL before/after atomic publication using a test-only PATH wrapper.
mkdir -p "$tmp/hooks"
cat >"$tmp/hooks/python3" <<'HOOK'
#!/bin/bash
set -eu
if [[ -n "${CPTR_TEST_CRASH:-}" && "${1:-}" == -I && "${2:-}" == */toolchain-provenance.py && "${3:-}" == publish ]]; then
  if [[ "$CPTR_TEST_CRASH" == before ]]; then
    kill -KILL "$PPID"
    exit 137
  fi
  /usr/bin/python3 "$@"
  if [[ "$CPTR_TEST_CRASH" == after ]]; then
    kill -KILL "$PPID"
    exit 137
  fi
else
  /usr/bin/python3 "$@"
fi
HOOK
chmod 755 "$tmp/hooks/python3"
for phase in before after; do
  rc=0
  PATH="$tmp/hooks:$PATH" CPTR_TEST_CRASH="$phase" install_fixture "$n" || rc=$?
  test "$rc" -eq 247 || test "$rc" -eq 137
  if [[ "$phase" == before ]]; then
    test ! -e /opt/cptr-toolchain
  else
    verify "$n"
  fi
done
verify "$n"
reject verify "$bad"
reject install_fixture "$n"
test "$(stat -c '%u:%a' /opt/cptr-toolchain/.cptr-provenance.json)" = 0:600
# Simulate post-publication interruption by starting a fresh verification process.
verify "$n"
# Exercise actual bootstrap dispatch against isolated, explicitly mocked host
# provisioning boundaries. No real account or package mutations are permitted.
mkdir "$tmp/bootstrap"
cp "$base/oneclick/bootstrap-development.sh" "$base/oneclick/toolchain-provenance.py" "$base/oneclick/global-installer-lock.py" "$tmp/bootstrap/"
cat >"$tmp/bootstrap/host-provision-transaction.py" <<'PY'
import pathlib, sys
assert sys.argv[1:] == ["--has-journal"]
sys.exit(0 if pathlib.Path(__file__).with_name("journal").exists() else 1)
PY
cat >"$tmp/bootstrap/provision-host.sh" <<'HOST'
#!/bin/bash
set -eu
printf '%s\n' "$1" >> "$(dirname "$0")/dispatch"
HOST
cat >"$tmp/bootstrap/provision-dependencies.sh" <<'DEPS'
#!/bin/bash
set -eu
test "$1" = --fresh-development-host
DEPS
printf '#!/bin/bash\nexit 99\n' >"$tmp/bootstrap/acquire-toolchain.sh"
cat >"$tmp/bootstrap/language-tools-runtime.py" <<'INTEL'
import pathlib,sys
assert sys.argv[1:]==["ensure-all"]
with pathlib.Path(__file__).with_name("intelligence-dispatch").open("a") as out:
    out.write("ensure-all\n")
INTEL
# Journal path exercises resume without real host mutation.
touch "$tmp/bootstrap/journal"
# Inject actual fsync failure inside the recovery process, not a fake CLI exit.
cat >"$tmp/hooks/recovery-fsync.py" <<'PY'
import os, runpy, sys
original = os.fsync
def fail_parent(fd):
    if os.readlink("/proc/self/fd/" + str(fd)) == "/opt":
        raise OSError("injected persistent destination parent fsync failure")
    return original(fd)
os.fsync = fail_parent
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
PY
cat >"$tmp/hooks/python3" <<'HOOK'
#!/bin/bash
set -eu
if [[ "${1:-}" == -I && "${2:-}" == */toolchain-provenance.py && "${3:-}" == recover ]]; then
  exec /usr/bin/python3 -I "$(dirname "$0")/recovery-fsync.py" "${@:2}"
fi
exec /usr/bin/python3 "$@"
HOOK
for attempt in 1 2; do
  reject env PATH="$tmp/hooks:$PATH" bash "$tmp/bootstrap/bootstrap-development.sh" 22.1.0 "$n" "$u"
  test ! -e "$tmp/bootstrap/dispatch"
  verify "$n"
done
echo 'Persistent recovery fsync failure blocked bootstrap dispatch twice'
bash "$tmp/bootstrap/bootstrap-development.sh" 22.1.0 "$n" "$u"
test "$(cat "$tmp/bootstrap/dispatch")" = --resume-host-provisioning
test "$(cat "$tmp/bootstrap/intelligence-dispatch")" = ensure-all
reject bash "$tmp/bootstrap/bootstrap-development.sh" 22.1.0 "$bad" "$u"
reject bash "$tmp/bootstrap/bootstrap-development.sh" 22.2.0 "$n" "$u"
test "$(wc -l < "$tmp/bootstrap/dispatch")" -eq 1
echo 'Bootstrap resume dispatch and digest/version rejection passed (mocked host boundary)'
printf '\n# tampered\n' >> /opt/cptr-toolchain/bin/node
reject verify "$n"
reject bash "$tmp/bootstrap/bootstrap-development.sh" 22.1.0 "$n" "$u"
test "$(wc -l < "$tmp/bootstrap/dispatch")" -eq 1
echo 'Privileged synthetic archive publication, lock exclusion and provenance checks passed'
INNER
