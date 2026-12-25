#!/usr/bin/env bash
set -euo pipefail
# Run only on a disposable GitHub-hosted runner with a real systemd manager.
[[ "${GITHUB_ACTIONS:-}" == true && "${1:-}" == --ephemeral-ci && "$(id -u)" == 0 ]] || exit 77
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
umask 077
# GitHub-hosted runners can have a writable /opt. Simulate fresh Ubuntu
# permissions only on this disposable runner, and restore them on exit.
opt_mode="$(stat -c %a /opt)"
opt_owner="$(stat -c %u:%g /opt)"
provisioned=0
cleanup() {
  local rc=$?
  trap - EXIT
  set +e
  if (( provisioned )); then
  rm -f /etc/systemd/system/cptr-backend.service /etc/systemd/system/cptr-mcp.service
  systemctl daemon-reload
  rm -f /etc/cptr/mcp.env /etc/cptr/backend.env
  rm -rf /opt/cptr/releases/qualification-fixture
  rmdir /etc/cptr /opt/cptr/releases /opt/cptr /var/lib/cptr/data /var/lib/cptr/mcp /var/lib/cptr
  userdel cptr
  if getent group cptr >/dev/null; then groupdel cptr; fi
  rm -f /var/lib/cptr-oneclick/lock
  rmdir /var/lib/cptr-oneclick
  fi
  chown "$opt_owner" /opt
  chmod "$opt_mode" /opt
  exit "$rc"
}
trap cleanup EXIT
chown root:root /opt
chmod go-w /opt
bash "$base/install.sh" --provision-fresh-host
provisioned=1
[[ "$(stat -c '%U:%G:%a' /var/lib/cptr/data)" == cptr:cptr:700 ]]
[[ "$(stat -c '%U:%G:%a' /etc/cptr)" == root:cptr:750 ]]
if bash "$base/install.sh" --provision-fresh-host; then exit 1; fi
bundle=/opt/cptr/releases/qualification-fixture/bundle
install -d -m 0700 "$bundle/units"
printf 'TOKEN=fixture-only\n' > "$bundle/mcp.env"
printf 'CPTR_DATA_DIR=/var/lib/cptr/data\n' > "$bundle/backend.env"
chmod 0600 "$bundle/mcp.env" "$bundle/backend.env"
for unit in cptr-backend cptr-mcp; do
  cat > "$bundle/units/$unit.service" <<'UNIT'
[Unit]
Description=CPTR isolated qualification fixture
[Service]
Type=oneshot
User=cptr
Group=cptr
ExecStart=/bin/true
[Install]
WantedBy=multi-user.target
UNIT
done
chmod 0600 "$bundle/units/"*.service
chmod 0666 "$bundle/units/cptr-backend.service"
if bash "$base/install.sh" --install-local-units "$bundle"; then exit 1; fi
[[ ! -e /etc/cptr/mcp.env && ! -e /etc/cptr/backend.env ]]
chmod 0600 "$bundle/units/cptr-backend.service"
systemd-analyze verify "$bundle/units/"*.service
bash "$base/install.sh" --install-local-units "$bundle"
[[ "$(stat -c '%U:%G:%a' /etc/cptr/mcp.env)" == root:cptr:640 ]]
[[ "$(stat -c '%U:%G:%a' /etc/cptr/backend.env)" == root:cptr:640 ]]
cmp "$bundle/backend.env" /etc/cptr/backend.env
cmp "$bundle/mcp.env" /etc/cptr/mcp.env
for unit in cptr-backend cptr-mcp; do
  [[ "$(systemctl show -p LoadState --value "$unit.service")" == loaded ]]
  if systemctl is-active --quiet "$unit.service" || systemctl is-enabled --quiet "$unit.service"; then exit 1; fi
done
before="$(stat -c '%i:%Y' /etc/cptr/mcp.env)"
bash "$base/install.sh" --install-local-units "$bundle"
[[ "$(stat -c '%i:%Y' /etc/cptr/mcp.env)" == "$before" ]]
cmp "$bundle/mcp.env" /etc/cptr/mcp.env
printf 'TOKEN=conflicting-fixture\n' > "$bundle/mcp.env"
if bash "$base/install.sh" --install-local-units "$bundle"; then exit 1; fi
grep -qx 'TOKEN=fixture-only' /etc/cptr/mcp.env
bash "$base/cptrctl" recover-local-units
echo "Actual fresh host provisioning and inactive unit transaction qualified"
