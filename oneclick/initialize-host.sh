#!/usr/bin/env bash
set -euo pipefail
# Initialize an already provisioned fresh development host. No service activation.
[[ $# == 1 || ( $# == 2 && "$2" == --verify ) ]] || { echo 'Usage: initialize-host.sh ROOT_OWNED_RELEASE' >&2; exit 64; }
[[ "$(id -u)" == 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${CPTR_INSTALLER_ENTRY_PID:-}" != "$$" ]]; then
  exec /usr/bin/python3 -I "$base/global-installer-lock.py" entry "$base/initialize-host.sh" "$@"
fi
/usr/bin/python3 -I "$base/global-installer-lock.py" check
release="$(realpath -e -- "$1")"
[[ "$release" =~ ^/opt/cptr/releases/[a-zA-Z0-9_-]+$ ]] || {
  echo 'Release path is outside the approved /opt/cptr/releases layout' >&2
  exit 65
}
[[ -x "$release/computer/.venv/bin/python" ]] || exit 66
if [[ ! -f "$release/build-complete" || -e "/var/lib/cptr-oneclick/sealed-prebuilt-${release##*/}" ]]; then
  /usr/bin/python3 -I "$base/bundle_integrity.py" validate-prebuilt "$release"
fi
python3 -I "$base/host-provision-transaction.py" --verify
[[ -d /var/lib/cptr-oneclick && ! -L /var/lib/cptr-oneclick && "$(stat -c '%u:%a' /var/lib/cptr-oneclick)" == 0:700 ]] || {
  echo 'Host state directory is not root-owned mode 0700' >&2
  exit 65
}
[[ ! -L /var/lib/cptr-oneclick/lock ]] || {
  echo 'Host state lock must not be a symlink' >&2
  exit 65
}
exec 9>>/var/lib/cptr-oneclick/lock
flock -n 9 || exit 75
require_quiescent() {
  local unit active
  for unit in cptr-backend cptr-mcp cptr-tunnel; do
    active="$(systemctl show --property=ActiveState --value "$unit.service")" || exit 65
    [[ "$active" == inactive ]] || exit 73
  done
  if pgrep -u cptr >/dev/null; then exit 73; else [[ $? == 1 ]] || exit 65; fi
}
require_quiescent
# Never execute a service-account-writable release as part of privileged setup.
unsafe_release_resource="$(find "$release" -xdev ! -type l \( ! -user root -o -perm /022 \) -printf '%p uid=%U mode=%m\n' -quit)"
[[ -z "$unsafe_release_resource" ]] || {
  printf 'Release contains a non-root-owned or writable-by-others resource: %s\n' "$unsafe_release_resource" >&2
  exit 65
}
data_identity="$(stat -c '%U:%G:%a' /var/lib/cptr/data)"
[[ "$data_identity" == cptr:cptr:700 ]] || {
  echo "CPTR data directory must be cptr:cptr mode 0700 (found $data_identity)" >&2
  exit 65
}
config_identity="$(stat -c '%U:%G:%a' /etc/cptr)"
[[ "$config_identity" == root:cptr:750 ]] || {
  echo "CPTR configuration directory must be root:cptr mode 0750 (found $config_identity)" >&2
  exit 65
}
if [[ "${2:-}" == --verify ]]; then
  # Root opens trusted installer source; the service identity receives code
  # over stdin, so a private installer checkout need not be exposed.
  runuser -u cptr -- /usr/bin/python3 -I - < "$base/verify-database-identity.py"
  require_quiescent
  exit 0
fi
token=/var/lib/cptr/data/oneclick-bootstrap.env
python="$release/computer/.venv/bin/python"
# This pinned command validates both the staged token file and the matching
# database user/key on every invocation. Its existing-token path refuses to
# rotate credentials and its DB recovery path fails closed on partial/mismatched
# identity state.
runuser -u cptr -- env CPTR_DATA_DIR=/var/lib/cptr/data PYTHONDONTWRITEBYTECODE=1 \
  "$python" -c 'import sys; from cptr.oneclick_bootstrap import load_or_create_token; load_or_create_token(sys.argv[1])' "$token"
# Persist the credential directory entry before the backend can commit its
# matching database identity. This closes the power-loss window between those
# two stores while keeping both operations owned by the service account.
python3 -I - <<'PY'
import os

fd = os.open("/var/lib/cptr/data", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    os.fsync(fd)
finally:
    os.close(fd)
PY
runuser -u cptr -- env CPTR_DATA_DIR=/var/lib/cptr/data PYTHONDONTWRITEBYTECODE=1 \
  "$python" -m cptr.oneclick_bootstrap --fresh --output "$token"
require_quiescent
echo 'Pinned backend bootstrap identity initialized or verified; configuration installation remains transactional.'

