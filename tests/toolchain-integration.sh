#!/usr/bin/env bash
set -euo pipefail
# Only disposable GitHub-hosted runners. Isolate /opt in a private mount namespace.
[[ $# == 1 && "$1" == --ephemeral-ci && "$(id -u)" == 0 && "${GITHUB_ACTIONS:-}" == true ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec unshare --mount --propagation private bash -s -- "$base" <<'INNER'
set -euo pipefail
base="$1"
tmp="$(mktemp -d)"
trap 'umount /opt; rm -rf -- "$tmp"' EXIT
mount -t tmpfs -o mode=0755 tmpfs /opt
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
while not pathlib.Path(sys.argv[2], "release").exists():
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
install_fixture "$n"
verify "$n"
reject verify "$bad"
reject install_fixture "$n"
test "$(stat -c '%u:%a' /opt/cptr-toolchain/.cptr-provenance.json)" = 0:600
# Simulate post-publication interruption by starting a fresh verification process.
verify "$n"
printf '\n# tampered\n' >> /opt/cptr-toolchain/bin/node
reject verify "$n"
echo 'Privileged synthetic archive publication, lock exclusion and provenance checks passed'
INNER
