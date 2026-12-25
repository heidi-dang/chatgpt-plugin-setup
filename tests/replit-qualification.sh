#!/usr/bin/env bash
set -euo pipefail
# Reserve 78 exclusively for successful offline qualification.
trap 'rc=$?; if [[ "$rc" == 78 ]]; then echo "FAIL unexpected exit 78" >&2; exit 1; fi' ERR
cd "$(dirname "${BASH_SOURCE[0]}")/.."
[[ $# == 1 && "$1" =~ ^[a-f0-9]{40}$ ]] || exit 64
[[ "$(git rev-parse HEAD)" == "$1" ]] || { echo 'FAIL revision'; exit 65; }
status="$(git status --porcelain --untracked-files=all)"
[[ -z "$status" ]] || { echo 'FAIL dirty checkout'; exit 65; }
printf 'revision=%s\n' "$1"
printf 'uid=%s kernel=%s pid1=%s\n' "$(id -u)" "$(uname -s)" "$(cat /proc/1/comm 2>/dev/null || echo unknown)"
for tool in python3 node uv systemctl unshare; do
  if command -v "$tool" >/dev/null; then printf 'AVAILABLE %s\n' "$tool"; else printf 'UNAVAILABLE %s\n' "$tool"; fi
done
python3 --version
if command -v node >/dev/null; then node --version; fi
if command -v uv >/dev/null; then uv --version; fi
bash tests/development-checks.sh
status="$(git status --porcelain --untracked-files=all)"
[[ "$(git rev-parse HEAD)" == "$1" && -z "$status" ]] || { echo 'FAIL checkout changed'; exit 65; }
echo 'PASS offline regression'
echo 'NOT_RUN privileged installation, runtime, backup/restore, rollback, reboot, public OAuth, live client'
echo 'INCOMPLETE full qualification'
exit 78
