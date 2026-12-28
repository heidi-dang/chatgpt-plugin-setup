#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cat >"$tmp/systemctl" <<'EOF'
#!/bin/bash
if [[ "${FAIL_UNIT:-}" == "$2" ]]; then echo inactive; exit 3; fi
echo active
EOF
cat >"$tmp/curl" <<'EOF'
#!/bin/bash
[[ "${FAIL_HEALTH:-0}" == 0 ]]
EOF
chmod +x "$tmp/systemctl" "$tmp/curl"
export PATH="$tmp:$PATH"
bash "$root/cptrctl" status
bash "$root/cptrctl" doctor --legacy-defaults
if FAIL_UNIT=cptr-mcp.service bash "$root/cptrctl" status; then exit 1; fi
if FAIL_HEALTH=1 bash "$root/cptrctl" doctor --legacy-defaults; then exit 1; fi
if bash "$root/cptrctl" doctor --unknown; then exit 1; fi
if bash "$root/cptrctl" unsupported; then exit 1; fi
echo 'Diagnostic success and failure paths passed'
