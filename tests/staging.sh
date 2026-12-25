#!/usr/bin/env bash
set -euo pipefail
base="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
printf 'fixture\n' > "$tmp/client"
digest="$(sha256sum "$tmp/client")"
digest="${digest%% *}"
bash "$base/oneclick/verify-client.sh" "$tmp/client" "$digest" "$tmp/verified"
cmp "$tmp/client" "$tmp/verified"
[[ "$(stat -c %a "$tmp/verified")" == 700 ]]
if bash "$base/oneclick/verify-client.sh" "$tmp/client" "$digest" "$tmp/verified"; then exit 1; fi
if bash "$base/oneclick/verify-client.sh" "$tmp/client" "$(printf '%064d' 0)" "$tmp/bad"; then exit 1; fi
[[ ! -e "$tmp/bad" ]]
ln -s "$tmp/client" "$tmp/link"
if bash "$base/oneclick/verify-client.sh" "$tmp/link" "$digest" "$tmp/bad"; then exit 1; fi
mkfifo "$tmp/fifo"
if timeout 5 bash "$base/oneclick/verify-client.sh" "$tmp/fifo" "$digest" "$tmp/bad"; then exit 1; fi
[[ ! -e "$tmp/bad" ]]
# Two concurrent publishers must not overwrite one another.
set +e
bash "$base/oneclick/verify-client.sh" "$tmp/client" "$digest" "$tmp/race" & p1=$!
bash "$base/oneclick/verify-client.sh" "$tmp/client" "$digest" "$tmp/race" & p2=$!
wait "$p1"; a=$?
wait "$p2"; b=$?
set -e
[[ "$a" == 0 && "$b" != 0 || "$b" == 0 && "$a" != 0 ]]
cmp "$tmp/client" "$tmp/race"
mkdir "$tmp/mock" "$tmp/root"
cp "$base/oneclick/stage.sh" "$tmp/mock/"
printf '#!/bin/bash\nexit 42\n' > "$tmp/mock/build-release.sh"
touch "$tmp/manifest"
if [[ "$(id -u)" != 0 ]]; then
  set +e
  bash "$tmp/mock/stage.sh" "$tmp/root" "$tmp/manifest"
  rc=$?
  set -e
  [[ "$rc" == 42 ]]
  grep -q ' FAILED ' "$tmp/root/staging.log"
  (flock -n 9; if bash "$tmp/mock/stage.sh" "$tmp/root" "$tmp/manifest"; then exit 1; fi) 9>"$tmp/root/.oneclick.lock"
fi
