#!/usr/bin/env bash
set -euo pipefail
base="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
[[ "$(id -u)" == 0 ]] || exit 77
python3 -I "$base/host-provision-transaction.py" --verify
exec python3 -I "$base/local-unit-transaction.py" "$@"
