#!/usr/bin/env bash
set -euo pipefail
# Read-only preflight; no host changes.
[[ -r /etc/os-release ]] || { echo "Missing OS metadata" >&2; exit 1; }
. /etc/os-release
[[ "$ID" == ubuntu && ( "$VERSION_ID" == 22.04 || "$VERSION_ID" == 24.04 ) ]] || { echo "Unsupported OS" >&2; exit 1; }
case "$(uname -m)" in x86_64|aarch64) ;; *) echo "Unsupported architecture" >&2; exit 1;; esac
for cmd in systemctl curl git sha256sum; do command -v "$cmd" >/dev/null || { echo "Missing prerequisite: $cmd" >&2; exit 1; }; done
for unit in cptr-backend.service cptr-mcp.service cptr-tunnel.service; do
  if systemctl cat "$unit" >/dev/null 2>&1; then
    echo "Existing service detected: $unit; migration required" >&2
    exit 1
  fi
done
printf 'Preflight passed: Ubuntu %s %s\n' "$VERSION_ID" "$(uname -m)"
