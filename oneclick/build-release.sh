#!/usr/bin/env bash
set -euo pipefail
# Build immutable source trees as an unprivileged account; never activate them.
[[ $# == 2 ]] || { echo 'Usage: build-release.sh STAGING_DIRECTORY RELEASE_MANIFEST' >&2; exit 64; }
[[ "$(id -u)" != 0 ]] || { echo 'Build must not run as root' >&2; exit 77; }
stage="$1"
manifest="$2"
[[ ! -e "$stage" ]] || { echo 'Staging directory already exists' >&2; exit 73; }
read_sha() {
  local value
  value="$(sed -n "s/^$1=//p" "$manifest")"
  [[ "$value" =~ ^[0-9a-f]{40}$ ]] || return 65
  printf '%s' "$value"
}
backend="$(read_sha BACKEND_SHA)"
plugin="$(read_sha PLUGIN_SHA)"
extension="$(read_sha EXTENSION_SHA)"
for cmd in git uv npm node; do command -v "$cmd" >/dev/null || exit 69; done
umask 077
mkdir -- "$stage"
checkout() {
  git init -q "$2"
  git -C "$2" remote add origin "$1"
  git -C "$2" fetch --depth=1 origin "$3"
  git -C "$2" checkout --detach FETCH_HEAD
  [[ "$(git -C "$2" rev-parse HEAD)" == "$3" ]]
}
checkout https://github.com/heidi-dang/computer.git "$stage/computer" "$backend"
checkout https://github.com/heidi-dang/chatgpt-computer-plugin.git "$stage/plugin" "$plugin"
checkout https://github.com/heidi-dang/chatgpt-chrome-extension.git "$stage/extension" "$extension"
[[ "$(node -p 'process.versions.node.split(".")[0]')" == 22 ]] || { echo 'Node 22 required' >&2; exit 69; }
(cd "$stage/computer" &&
 npm ci --prefix cptr/frontend &&
 npm --prefix cptr/frontend run build:clean &&
 UV_LINK_MODE=copy UV_PYTHON_INSTALL_DIR="$stage/python-runtime" UV_PYTHON_PREFERENCE=only-managed uv sync --frozen --all-extras --group dev &&
 export CPTR_DATA_DIR="$stage/test-data" &&
 .venv/bin/python -c "import asyncio; from cptr.utils.db import init_db; asyncio.run(init_db())" &&
 .venv/bin/python -m pytest -q)
(cd "$stage/plugin" && npm ci && npm run typecheck && npm test && npm run build && CPTR_BACKEND_REPO="$stage/computer" CPTR_EXTENSION_REPO="$stage/extension" npm run check:cross-repo-contract)
printf '%s\n' "$backend $plugin $extension" >"$stage/build-complete"
echo 'Staged build complete; activation requires separate qualification.'

