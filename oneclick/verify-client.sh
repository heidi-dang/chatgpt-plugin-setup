#!/usr/bin/env bash
set -euo pipefail
# Verify an independently trusted digest before installing a tunnel executable.
[[ $# == 3 ]] || { echo 'Usage: verify-client.sh FILE SHA256 DESTINATION' >&2; exit 64; }
[[ "$2" =~ ^[0-9a-f]{64}$ ]] || exit 65
[[ -f "$1" && ! -L "$1" ]] || exit 66
actual="$(sha256sum -- "$1")"
[[ "${actual%% *}" == "$2" ]] || { echo 'Tunnel client digest mismatch' >&2; exit 65; }
[[ ! -e "$3" && ! -L "$3" ]] || { echo 'Destination exists' >&2; exit 73; }
(umask 077; set -o noclobber; cat -- "$1" > "$3")
chmod 0700 -- "$3"
echo 'Digest verified; publisher provenance must be established separately.'
