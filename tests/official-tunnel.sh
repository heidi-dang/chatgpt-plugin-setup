#!/usr/bin/env bash
set -euo pipefail
# No runtime keys or calls to the OpenAI control plane are needed.
[[ "$(id -u)" != 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
umask 077
mkdir -p "$tmp/release/computer/.venv/bin" "$tmp/release/plugin/dist/server"
touch "$tmp/release/build-complete" "$tmp/release/plugin/dist/server/index.js"
printf '#!/bin/sh\nexit 78\n' > "$tmp/release/computer/.venv/bin/cptr"
chmod 0700 "$tmp/release/computer/.venv/bin/cptr"
printf 'CPTR_API_TOKEN=%064d\n' 1 > "$tmp/token"
node="$(realpath -e -- "$(command -v node)")"
[[ "$("$node" -p 'process.versions.node.split(".")[0]')" == 22 ]] || {
  echo 'Official tunnel qualification requires Node 22 from the runner toolchain' >&2
  exit 69
}
GITHUB_ACTIONS=true CPTR_ONECLICK_CI=true CPTR_NODE_RUNTIME="$node" \
  bash "$base/install.sh" --prepare "$tmp/release" "$tmp/token" "$tmp/bundle"
test -s "$tmp/bundle/tunnel.zip"
test -x "$tmp/bundle/tunnel-client"
version="$(timeout 20 "$tmp/bundle/tunnel-client" --version)"
printf '%s\n' "$version" | grep -Eq '(^|[^[:digit:]])v?0\.0\.23([^[:digit:]]|$)'
timeout 20 "$tmp/bundle/tunnel-client" help quickstart > "$tmp/quickstart"
test -s "$tmp/quickstart"
echo 'Official pinned tunnel-client v0.0.23 acquisition, extraction and execution passed'
