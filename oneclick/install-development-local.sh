#!/usr/bin/env bash
set -euo pipefail
# Development-only orchestration for an already built, root-sealed final-path release.
[[ "$(id -u)" == 0 ]] || exit 77
[[ $# == 1 || ( $# == 2 && ( "$2" == --bundle-only || "$2" == --verify-bundle ) ) ]] || exit 64
mode="${2:-}"
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${CPTR_INSTALLER_ENTRY_PID:-}" != "$$" ]]; then
  exec /usr/bin/python3 -I "$base/global-installer-lock.py" entry "$base/install-development-local.sh" "$@"
fi
/usr/bin/python3 -I "$base/global-installer-lock.py" check
release="$(realpath -e -- "$1")"
[[ "$release" =~ ^/opt/cptr/releases/[a-zA-Z0-9_-]+$ ]] || exit 65
for dir in /opt /opt/cptr /opt/cptr/releases "$release" /var/lib/cptr-oneclick; do
  [[ -d "$dir" && ! -L "$dir" && "$(stat -c %u "$dir")" == 0 ]] || exit 65
  [[ -z "$(find "$dir" -maxdepth 0 -perm /022 -print)" ]] || exit 65
done
python3 -I "$base/host-provision-transaction.py" --verify
[[ "$(stat -c %a /var/lib/cptr-oneclick)" == 700 ]] || exit 65
[[ ! -L /var/lib/cptr-oneclick/orchestrate.lock ]] || exit 65
umask 077
exec 8>>/var/lib/cptr-oneclick/orchestrate.lock
flock -n 8 || exit 75
python3 -I "$base/cleanup-token-staging.py"
[[ ! -L "$release/bundle" ]] || exit 65
if [[ -z "$mode" ]]; then
  bash "$base/initialize-host.sh" "$release"
fi
tmp="$(mktemp -d /var/lib/cptr-oneclick/token.XXXXXXXX)"
cleanup() {
  if [[ -n "${tmp:-}" && -d "$tmp" && ! -L "$tmp" ]]; then
    rm -rf -- "$tmp"
  fi
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
# Read as the service account, never follow a service-owned path as root.
runuser -u cptr -- python3 -I -c 'import os,stat,sys,re
fd=os.open(sys.argv[1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
s=os.fstat(fd)
if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077: raise SystemExit(65)
data=os.read(fd,256)
if not re.fullmatch(rb"CPTR_API_TOKEN=[A-Za-z0-9_-]{64}\n",data): raise SystemExit(65)
sys.stdout.buffer.write(data)' /var/lib/cptr/data/oneclick-bootstrap.env > "$tmp/token"
if [[ -e "$release/bundle" || -L "$release/bundle" ]]; then
  python3 -I "$base/validate-resume-bundle.py" "$release" "$tmp/token"
else
  [[ "$mode" != --verify-bundle ]] || exit 66
  bash "$base/prepare.sh" "$release" "$tmp/token" "$release/bundle" --root-local-qualification
fi
if [[ -n "$mode" ]]; then exit 0; fi
bash "$base/install-local-units.sh" "$release/bundle"
echo 'Local installation prepared; activation and production qualification remain gated.'
