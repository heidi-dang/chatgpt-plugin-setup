#!/usr/bin/env bash
set -euo pipefail
# Explicit fresh development installation; no production enablement.
[[ $# == 3 && "$(id -u)" == 0 ]] || exit 64
[[ "$1" =~ ^22\.[0-9]+\.[0-9]+$ && "$2" =~ ^[a-f0-9]{64}$ && "$3" =~ ^[a-f0-9]{64}$ ]] || exit 65
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Require trusted root-controlled installer source before privileged orchestration.
[[ -z "$(find "$base" -xdev ! -type l \( ! -user root -o -perm /022 \) -print -quit)" ]] || exit 65
if python3 -I "$base/host-provision-transaction.py" --has-journal; then
  exec bash "$base/provision-host.sh" --resume-host-provisioning
else
  journal_status=$?
  [[ "$journal_status" == 1 ]] || exit "$journal_status"
fi
for p in /opt/cptr /etc/cptr /var/lib/cptr /opt/cptr-toolchain; do
  [[ ! -e "$p" && ! -L "$p" ]] || exit 73
done
bash "$base/provision-dependencies.sh" --fresh-development-host
bash "$base/acquire-toolchain.sh" "$@"
bash "$base/provision-host.sh" --fresh-development-host
echo 'Base host and toolchain provisioned. Final-path build and runtime activation remain separately gated.'
