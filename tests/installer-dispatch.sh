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
# Exercise the exact dispatch on Ubuntu; elsewhere adapt only the isolated
# fixture copy, never the privileged production entry point.
if [[ ! -x /usr/bin/python3 ]]; then
  python3 - "$tmp/install.sh" <<'PY'
import pathlib, sys
path = pathlib.Path(sys.argv[1])
source = path.read_text()
needle = 'exec /usr/bin/python3 -I "$base/oneclick/installer-resource-adapters.py"'
assert source.count(needle) == 1
path.write_text(source.replace(needle, needle.replace('/usr/bin/python3', 'python3')))
PY
  echo 'Fixture-only interpreter adaptation; privileged dispatch not qualified'
fi
for entry in --development-installer; do
for mode in fresh resume status verify; do
  rc=0
  bash "$tmp/install.sh" "$entry" "$mode" release 22.1.0 node-digest uv-digest || rc=$?
  [[ "$rc" == 42 ]]
done
done
cat > "$tmp/oneclick/development-dispatcher.py" <<'PYFIXTURE'
import sys
assert sys.flags.isolated
assert sys.argv[1] in ("fresh", "resume", "status", "verify")
assert sys.argv[2:] == ["release", "22.1.0", "node-digest", "uv-digest"]
sys.exit(43)
PYFIXTURE
if [[ ! -x /usr/bin/python3 ]]; then
  python3 - "$tmp/install.sh" <<'PYADAPT'
import pathlib, sys
path = pathlib.Path(sys.argv[1])
source = path.read_text()
needle = 'exec /usr/bin/python3 -I "$base/oneclick/development-dispatcher.py"'
assert source.count(needle) == 1
path.write_text(source.replace(needle, needle.replace('/usr/bin/python3', 'python3')))
PYADAPT
fi
for mode in fresh resume status verify; do
  rc=0
  bash "$tmp/install.sh" --development "$mode" release 22.1.0 node-digest uv-digest || rc=$?
  [[ "$rc" == 43 ]]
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
