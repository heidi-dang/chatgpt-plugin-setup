#!/usr/bin/env bash
set -euo pipefail
# Render service artifacts only. No privileged writes or activation.
[[ $# == 2 ]] || { echo 'Usage: render-services.sh RELEASE_DIRECTORY OUTPUT_DIRECTORY' >&2; exit 64; }
release="$(realpath -e -- "$1")"
[[ "$release" =~ ^/[a-zA-Z0-9_./-]+$ ]] || exit 65
[[ -f "$release/build-complete" && -x "$release/computer/.venv/bin/cptr" && -f "$release/plugin/dist/server/index.js" ]] || exit 66
[[ ! -e "$2" && ! -L "$2" ]] || exit 73
node="${CPTR_NODE_RUNTIME:-}"
if [[ -n "$node" ]]; then
  [[ "${CPTR_ONECLICK_CI:-}" == true && "${GITHUB_ACTIONS:-}" == true && "$node" == /* && -x "$node" && ! -L "$node" ]] || exit 77
elif [[ -x /opt/cptr-toolchain/bin/node ]]; then
  node=/opt/cptr-toolchain/bin/node
elif [[ -x /usr/bin/node ]]; then
  node=/usr/bin/node
else
  echo "No qualified Node runtime at /opt/cptr-toolchain/bin/node or /usr/bin/node" >&2
  exit 69
fi
umask 077
mkdir -m 0700 -- "$2"
cat >"$2/cptr-backend.service" <<EOF
[Unit]
Description=CPTR backend
After=network.target

[Service]
User=cptr
Group=cptr
WorkingDirectory=$release/computer
Environment=CPTR_DATA_DIR=/var/lib/cptr/data
EnvironmentFile=/etc/cptr/backend.env
ExecStart=$release/computer/.venv/bin/cptr run --host 127.0.0.1 --port 8000 --headless
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
cat >"$2/cptr-mcp.service" <<EOF
[Unit]
Description=CPTR private MCP adapter
Requires=cptr-backend.service
After=cptr-backend.service

[Service]
User=cptr
Group=cptr
WorkingDirectory=$release/plugin
EnvironmentFile=/etc/cptr/mcp.env
Environment=PATH=/opt/cptr-toolchain/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=$node $release/plugin/dist/server/index.js
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
chmod 0600 -- "$2/cptr-backend.service" "$2/cptr-mcp.service"
echo 'Service definitions staged; activation is not authorized by this command.'
