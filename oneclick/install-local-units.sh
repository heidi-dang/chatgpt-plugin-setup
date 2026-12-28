#!/usr/bin/env bash
set -euo pipefail
base="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${CPTR_INSTALLER_ENTRY_PID:-}" != "$$" ]]; then
  exec /usr/bin/python3 -I "$base/global-installer-lock.py" entry "$base/install-local-units.sh" "$@"
fi
/usr/bin/python3 -I "$base/global-installer-lock.py" check
[[ "$(id -u)" == 0 ]] || exit 77
python3 -I "$base/host-provision-transaction.py" --verify
exec python3 -I "$base/local-unit-transaction.py" "$@"
