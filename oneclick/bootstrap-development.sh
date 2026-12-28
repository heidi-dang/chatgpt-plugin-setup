#!/usr/bin/env bash
set -euo pipefail
# Non-destructive Ubuntu development bootstrap; never activate unrelated services.
[[ $# == 3 && "$(id -u)" == 0 ]] || exit 64
[[ "$1" =~ ^22\.[0-9]+\.[0-9]+$ && "$2" =~ ^[a-f0-9]{64}$ && "$3" =~ ^[a-f0-9]{64}$ ]] || exit 65
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${CPTR_INSTALLER_ENTRY_PID:-}" != "$$" ]]; then
  exec /usr/bin/python3 -I "$base/global-installer-lock.py" entry "$base/bootstrap-development.sh" "$@"
fi
/usr/bin/python3 -I "$base/global-installer-lock.py" check
# Require trusted root-controlled installer source before privileged orchestration.
[[ -z "$(find "$base" -xdev ! -type l \( ! -user root -o -perm /022 \) -print -quit)" ]] || exit 65
verify_toolchain() {
  python3 -I "$base/toolchain-provenance.py" recover /opt/cptr-toolchain "$2" "$3"
  [[ "$(/opt/cptr-toolchain/bin/node -p 'process.versions.node')" == "$1" ]] || exit 65
}
if python3 -I "$base/host-provision-transaction.py" --has-journal; then
  verify_toolchain "$@"
  bash "$base/provision-host.sh" --resume-host-provisioning
  /usr/bin/python3 -I "$base/language-tools-runtime.py" ensure-all
  exit 0
else
  journal_status=$?
  [[ "$journal_status" == 1 ]] || exit "$journal_status"
fi
for p in /opt/cptr /etc/cptr /var/lib/cptr; do
  [[ ! -e "$p" && ! -L "$p" ]] || exit 73
done
bash "$base/provision-dependencies.sh" --existing-ubuntu-host
if [[ ! -e /opt/cptr-toolchain && ! -L /opt/cptr-toolchain ]]; then
  bash "$base/acquire-toolchain.sh" "$@"
fi
verify_toolchain "$@"
bash "$base/provision-host.sh" --fresh-development-host
/usr/bin/python3 -I "$base/language-tools-runtime.py" ensure-all
echo 'Base host and toolchain provisioned. Final-path build and runtime activation remain separately gated.'
