#!/usr/bin/env bash
set -euo pipefail
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/release/computer/.venv/bin" "$tmp/release/plugin/dist/server"
touch "$tmp/release/build-complete" "$tmp/release/plugin/dist/server/index.js"
printf '#!/bin/sh\nexit 78\n' > "$tmp/release/computer/.venv/bin/cptr"
chmod 700 "$tmp/release/computer/.venv/bin/cptr"
umask 077
printf 'CPTR_API_TOKEN=%064d\n' 1 > "$tmp/token"
printf '#!/bin/sh\nprintf "22\\n"\n' > "$tmp/node22"
chmod 0700 "$tmp/node22"
GITHUB_ACTIONS=true CPTR_ONECLICK_CI=true CPTR_NODE_RUNTIME="$tmp/node22" bash "$base/install.sh" --prepare "$tmp/release" "$tmp/token" "$tmp/bundle" --offline-test
test -x "$tmp/bundle/tunnel-client"
[[ "$(stat -c %a "$tmp/.prepare.lock")" == 600 ]]
[[ "$(stat -c %a "$tmp/bundle/backend.env")" == 600 ]]
grep -qx "CPTR_DATA_DIR=/var/lib/cptr/data" "$tmp/bundle/backend.env"
test -f "$tmp/bundle/units/cptr-mcp.service"
grep -q UNQUALIFIED "$tmp/bundle/STATUS"
chmod 0666 "$tmp/.prepare.lock"
GITHUB_ACTIONS=true CPTR_ONECLICK_CI=true CPTR_NODE_RUNTIME="$tmp/node22" bash "$base/install.sh" --prepare "$tmp/release" "$tmp/token" "$tmp/bundle-retry" --offline-test
[[ "$(stat -c %a "$tmp/.prepare.lock")" == 600 ]]
if bash "$base/install.sh" --prepare "$tmp/release" "$tmp/token" "$tmp/bundle" --offline-test; then exit 1; fi
chmod 644 "$tmp/token"
if bash "$base/install.sh" --prepare "$tmp/release" "$tmp/token" "$tmp/failed" --offline-test; then exit 1; fi
test ! -e "$tmp/failed"
test -z "$(find "$tmp" -maxdepth 1 -name '.prepare.????????')"
