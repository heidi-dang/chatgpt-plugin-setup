#!/usr/bin/env bash
set -euo pipefail
# Initial bootstrap: intentionally refuses deployment until release qualification.
if [[ "${1:-}" == --help ]]; then
  echo 'CPTR OneClick development bootstrap: --preflight performs read-only host checks.'
  exit 0
fi
base="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${1:-}" == --preflight ]]; then
  exec bash "$base/oneclick/preflight.sh"
fi
echo 'Installation blocked: no signed, qualified zero-domain release tuple yet.' >&2
exit 78
