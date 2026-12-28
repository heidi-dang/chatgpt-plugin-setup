#!/usr/bin/env bash
set -euo pipefail
base="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/release/computer/.venv/bin" "$tmp/release/plugin/dist/server"
touch "$tmp/release/build-complete" "$tmp/release/plugin/dist/server/index.js"
touch "$tmp/release/computer/.venv/bin/cptr"
chmod +x "$tmp/release/computer/.venv/bin/cptr"
printf '#!/bin/sh\nprintf "22\\n"\n' > "$tmp/node22"
chmod 0700 "$tmp/node22"
GITHUB_ACTIONS=true CPTR_ONECLICK_CI=true CPTR_NODE_RUNTIME="$tmp/node22" bash "$base/oneclick/render-services.sh" "$tmp/release" "$tmp/units"
grep -q '127.0.0.1 --port 8000' "$tmp/units/cptr-backend.service"
grep -q 'User=cptr' "$tmp/units/cptr-mcp.service"
GITHUB_ACTIONS=true CPTR_ONECLICK_CI=true CPTR_NODE_RUNTIME="$tmp/node22" \
  bash "$base/oneclick/render-services.sh" "$tmp/release" "$tmp/custom-units" 18000
grep -q '127.0.0.1 --port 18000' "$tmp/custom-units/cptr-backend.service"

if bash "$base/oneclick/render-services.sh" "$tmp/release" "$tmp/units"; then exit 1; fi
umask 077
printf 'CPTR_API_TOKEN=%064d\n' 1 > "$tmp/token"
python3 "$base/oneclick/render-mcp-env.py" "$tmp/token" "$tmp/mcp.env"
[[ "$(stat -c %a "$tmp/mcp.env")" == 600 ]]
python3 "$base/oneclick/render-mcp-env.py" "$tmp/token" "$tmp/custom-mcp.env" 18000 18787
grep -qx 'PORT=18787' "$tmp/custom-mcp.env"
grep -qx 'CPTR_BASE_URL=http://127.0.0.1:18000' "$tmp/custom-mcp.env"

python3 - "$tmp/mcp.env" <<'PY'
import sys
from pathlib import Path
env = dict(line.split("=", 1) for line in Path(sys.argv[1]).read_text().splitlines())
assert env["HOST"] == "127.0.0.1"
assert env["CPTR_TRANSPORT"] == "openai-tunnel"
assert len({env[k] for k in ("CPTR_API_TOKEN", "MCP_ACCESS_TOKEN", "CPTR_LIVE_TICKET_SECRET")}) == 3
assert all(len(env[k]) == 64 for k in ("CPTR_API_TOKEN", "MCP_ACCESS_TOKEN", "CPTR_LIVE_TICKET_SECRET"))
PY
if python3 "$base/oneclick/render-mcp-env.py" "$tmp/token" "$tmp/mcp.env"; then exit 1; fi
chmod 644 "$tmp/token"
if python3 "$base/oneclick/render-mcp-env.py" "$tmp/token" "$tmp/bad"; then exit 1; fi
[[ ! -e "$tmp/bad" ]]
