#!/usr/bin/env bash
set -euo pipefail
base="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cp "$base/install.sh" "$tmp/"
mkdir "$tmp/oneclick"
printf '#!/bin/bash\n[[ "$#" == 1 && "$1" == fixture ]] || exit 64\nexit 42\n' > "$tmp/oneclick/install-development-local.sh"
set +e
bash "$tmp/install.sh" --install-development-local fixture
rc=$?
set -e
[[ "$rc" == 42 ]]
cat > "$tmp/oneclick/installer-resource-adapters.py" <<'PY'
import sys
assert sys.flags.isolated
assert sys.argv[1] in ("fresh", "resume", "status", "verify")
assert sys.argv[2:] == ["release", "22.1.0", "node-digest", "uv-digest"]
sys.exit(42)
PY
for mode in fresh resume status verify; do
  rc=0
  bash "$tmp/install.sh" --development-installer "$mode" release 22.1.0 node-digest uv-digest || rc=$?
  [[ "$rc" == 42 ]]
done
rc=0
bash "$tmp/install.sh" --development-installer invalid release 22.1.0 node-digest uv-digest || rc=$?
[[ "$rc" == 64 ]]
rc=0
bash "$tmp/install.sh" --development-installer fresh release || rc=$?
[[ "$rc" == 64 ]]
# Check all literal dispatch paths against the actual repository.
python3 - "$base" <<'PY'
import pathlib, re, sys
root = pathlib.Path(sys.argv[1])
paths = re.findall(r'\$base/([^"]+)', (root/"install.sh").read_text())
assert paths
for path in paths:
    assert (root/path).is_file(), path
PY
