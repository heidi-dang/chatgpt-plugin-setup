#!/usr/bin/env bash
set -euo pipefail
# Durable fresh-host provisioning or explicit journal recovery. Does not activate services.
[[ $# == 1 && ( "${1:-}" == --fresh-development-host || "${1:-}" == --resume-host-provisioning ) ]] || exit 64
[[ "$(id -u)" == 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bash "$base/preflight.sh"
mode=--fresh
[[ "${1:-}" == --resume-host-provisioning ]] && mode=--resume
exec python3 -I "$base/host-provision-transaction.py" "$mode"
