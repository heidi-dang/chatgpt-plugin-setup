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
journal_identity=
transaction_lock_identity=
resource_fingerprint() {
  stat -c '%d:%i:%u:%g:%a' \
    /etc/cptr /opt/cptr /opt/cptr/releases /var/lib/cptr \
    /var/lib/cptr/data /var/lib/cptr/mcp /var/lib/cptr-oneclick \
    /var/lib/cptr-oneclick/lock
  printf 'uid=%s gid=%s\n' "$(id -u cptr)" "$(id -g cptr)"
}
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
    if [[ -n "$journal_identity" && -f /var/lib/.cptr-oneclick-provision.json \
        && ! -L /var/lib/.cptr-oneclick-provision.json \
        && "$(stat -c '%d:%i' /var/lib/.cptr-oneclick-provision.json)" == "$journal_identity" ]]; then
      rm -f /var/lib/.cptr-oneclick-provision.json
    fi
    if [[ -n "$transaction_lock_identity" && -f /var/lib/.cptr-oneclick-provision.lock \
        && ! -L /var/lib/.cptr-oneclick-provision.lock \
        && "$(stat -c '%d:%i' /var/lib/.cptr-oneclick-provision.lock)" == "$transaction_lock_identity" ]]; then
      rm -f /var/lib/.cptr-oneclick-provision.lock
    fi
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
journal_identity="$(stat -c '%d:%i' /var/lib/.cptr-oneclick-provision.json)"
transaction_lock_identity="$(stat -c '%d:%i' /var/lib/.cptr-oneclick-provision.lock)"
[[ "$(stat -c '%U:%G:%a' /var/lib/cptr/data)" == cptr:cptr:700 ]]
[[ "$(stat -c '%U:%G:%a' /etc/cptr)" == root:cptr:750 ]]
before_resume="$(resource_fingerprint)"
bash "$base/install.sh" --resume-host-provisioning
[[ "$(resource_fingerprint)" == "$before_resume" ]]
# Real host journal/account resume through the unified bootstrap, using
# synthetic archives in a private /opt mount and the real host paths.
# Bind the existing /opt/cptr tree into the private mount to preserve identity.
export CPTR_TEST_BASE="$base"
unshare --mount --propagation private bash -s <<'BOOTSTRAP'
set -euo pipefail
tmp="$(mktemp -d)"
trap 'umount /opt/cptr 2>/dev/null || true; umount /opt 2>/dev/null || true; umount "$tmp/host" 2>/dev/null || true; rm -rf -- "$tmp"' EXIT
mkdir "$tmp/host"
mount --bind /opt/cptr "$tmp/host"
mount -t tmpfs -o mode=0755 tmpfs /opt
mkdir /opt/cptr
mount --bind "$tmp/host" /opt/cptr
mkdir -p "$tmp/node/root/bin" "$tmp/uv/root" "$tmp/source"
cp -a "$CPTR_TEST_BASE/oneclick/." "$tmp/source/"
chown -R root:root "$tmp/source"
chmod -R go-w "$tmp/source"
printf '#!/bin/sh\ncase "$2" in *split*) echo 22;; *) echo 22.1.0;; esac\n' > "$tmp/node/root/bin/node"
printf '#!/bin/sh\necho uv 0.12.10\n' > "$tmp/uv/root/uv"
chmod 755 "$tmp/node/root/bin/node" "$tmp/uv/root/uv"
tar -C "$tmp/node" -cJf "$tmp/node.tar.xz" root
tar -C "$tmp/uv" -czf "$tmp/uv.tar.gz" root
n="$(sha256sum "$tmp/node.tar.xz" | cut -d' ' -f1)"
u="$(sha256sum "$tmp/uv.tar.gz" | cut -d' ' -f1)"
bash "$tmp/source/install-toolchain.sh" "$tmp/node.tar.xz" "$n" "$tmp/uv.tar.gz" "$u"
bash "$tmp/source/bootstrap-development.sh" 22.1.0 "$n" "$u"
if bash "$tmp/source/bootstrap-development.sh" 22.2.0 "$n" "$u"; then exit 1; fi
printf '\n# tampered\n' >> /opt/cptr-toolchain/bin/node
if bash "$tmp/source/bootstrap-development.sh" 22.1.0 "$n" "$u"; then exit 1; fi
echo 'Unified bootstrap validated actual committed host journal and account resume'
BOOTSTRAP
[[ "$(resource_fingerprint)" == "$before_resume" ]]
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
