#!/usr/bin/env bash
set -euo pipefail
# Render service artifacts only. No privileged writes or activation.
[[ $# == 2 || $# == 3 ]] || { echo 'Usage: render-services.sh RELEASE_DIRECTORY OUTPUT_DIRECTORY [BACKEND_PORT]' >&2; exit 64; }
backend_port="${3:-8000}"
[[ "$backend_port" =~ ^[0-9]{4,5}$ ]] && (( backend_port >= 1024 && backend_port <= 65535 )) || exit 65
release="$(realpath -e -- "$1")"
[[ "$release" =~ ^/[a-zA-Z0-9_./-]+$ ]] || exit 65
[[ -x "$release/computer/.venv/bin/cptr" && -f "$release/plugin/dist/server/index.js" ]] || exit 66
[[ ! -e "$2" && ! -L "$2" ]] || exit 73
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ ! -f "$release/build-complete" || -e "/var/lib/cptr-oneclick/sealed-prebuilt-${release##*/}" ]]; then
  /usr/bin/python3 -I "$base/bundle_integrity.py" validate-prebuilt "$release"
fi
node="$(python3 -I "$base/node_runtime.py")"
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
ExecStart=$release/computer/.venv/bin/cptr run --host 127.0.0.1 --port $backend_port --headless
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
