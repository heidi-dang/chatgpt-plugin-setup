#!/usr/bin/env bash
set -euo pipefail
base="$(cd "$(dirname "$0")/.." && pwd)"
[[ "$(id -u)" != 0 ]] || exit 77
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
mkdir "$tmp/bin"
for cmd in git uv npm node java; do
  printf '#!/bin/bash\nexit 99\n' > "$tmp/bin/$cmd"
done
printf '#!/bin/bash\necho javac 21.0.1\n' > "$tmp/bin/javac"
chmod +x "$tmp/bin/"*
rc=0
PATH="$tmp/bin:$PATH" bash "$base/oneclick/build-release.sh" "$tmp/stage" "$base/oneclick/releases.env" || rc=$?
[[ "$rc" == 69 && ! -e "$tmp/stage" ]]
# Malformed or duplicate pins must fail before checkout or publication.
cp "$base/oneclick/releases.env" "$tmp/manifest"
printf 'BACKEND_SHA=invalid\n' >> "$tmp/manifest"
rc=0
PATH="$tmp/bin:$PATH" bash "$base/oneclick/build-release.sh" "$tmp/duplicate" "$tmp/manifest" || rc=$?
[[ "$rc" == 65 && ! -e "$tmp/duplicate" ]]
echo 'Build prerequisite and duplicate-pin refusal passed (isolated command fixtures).'
# Exercise the real orchestration with disposable command fixtures. No network.
printf '#!/bin/bash\necho javac 17.0.1\n' > "$tmp/bin/javac"
cat > "$tmp/bin/git" <<'MOCK'
#!/bin/bash
set -eu
if [[ "$1" == init ]]; then mkdir -p "$3"; exit; fi
cd "$2"; shift 2
case "$1" in
fetch) printf '%s\n' "${@: -1}" > .fixture-sha;;
rev-parse) cat .fixture-sha;;
esac
MOCK
printf '#!/bin/bash\necho 22\n' > "$tmp/bin/node"
cat > "$tmp/bin/npm" <<'MOCK'
#!/bin/bash
if [[ "$FAIL_GATE" == hardkill ]]; then echo "$$" > "$INTERRUPT_READY"; sleep 4; touch "$INTERRUPT_READY.escaped"; fi
if [[ "$FAIL_GATE" == interrupt ]]; then touch "$INTERRUPT_READY"; sleep 30; fi
if [[ "$PWD" == */extension && "$*" == 'run check' && "$FAIL_GATE" == extension ]]; then exit 42; fi
if [[ "$FAIL_GATE" == compact ]]; then
  case "$PWD" in
    */computer) mkdir -p cptr/frontend/node_modules; chmod 700 cptr cptr/frontend cptr/frontend/node_modules ;;
    */plugin) mkdir -p node_modules dist/server; chmod 700 "$PWD" node_modules dist dist/server; printf server > dist/server/index.js ;;
    */extension) mkdir -p node_modules dist; chmod 700 "$PWD" node_modules dist; printf manifest > dist/manifest.json ;;
  esac
fi
exit 0
MOCK
cat > "$tmp/bin/uv" <<'MOCK'
#!/bin/bash
set -eu
case "$1" in
sync) mkdir -m 700 -p .venv/bin "$UV_PYTHON_INSTALL_DIR"; [[ "$(stat -c %a "$PWD")" == 700 && "$(stat -c %a .venv)" == 700 && "$(stat -c %a "$UV_PYTHON_INSTALL_DIR")" == 700 ]]; printf '#!/bin/bash\nexit 0\n' > .venv/bin/python; cp .venv/bin/python .venv/bin/cptr; chmod +x .venv/bin/*;;
build)
    if [[ "$FAIL_GATE" == wheel ]]; then exit 41; fi
    mkdir -p "$4" cptr/frontend/build
    printf index > cptr/frontend/build/index.html
    printf worker > cptr/frontend/build/worker.js
    python3 - "$4/fixture.whl" "$FAIL_GATE" <<'PY'
import base64, csv, hashlib, io, sys, zipfile
from pathlib import Path
files = {p.as_posix(): p.read_bytes() for p in Path("cptr/frontend/build").glob("*")
         if not (sys.argv[2] == "inventory" and p.name == "worker.js")}
dist = "fixture-0.0.1.dist-info/"
files[dist + "WHEEL"] = b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
files[dist + "METADATA"] = b"Metadata-Version: 2.1\nName: fixture\nVersion: 0.0.1\n"
record = io.StringIO(newline="")
writer = csv.writer(record)
for name, data in files.items():
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    writer.writerow((name, "sha256=" + digest, len(data)))
writer.writerow((dist + "RECORD", "", ""))
files[dist + "RECORD"] = record.getvalue().encode()
with zipfile.ZipFile(sys.argv[1], "w") as wheel:
    for name, data in files.items():
        wheel.writestr(name, data)
PY
    ;;
esac
MOCK
chmod +x "$tmp/bin/"*
# Default ACLs can override umask for shell redirection.
if command -v setfacl >/dev/null; then
  setfacl -d -m u::rwx,g::rwx,o::--- "$tmp"
fi
for gate in wheel inventory extension success; do
  rc=0
  FAIL_GATE="$gate" PATH="$tmp/bin:$PATH" bash "$base/oneclick/build-release.sh" "$tmp/$gate" "$base/oneclick/releases.env" || rc=$?
  python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["exit_code"] == int(sys.argv[2])' "$tmp/$gate.status.json" "$rc"
  case "$gate" in
    wheel) [[ "$rc" == 41 && ! -e "$tmp/$gate/build-complete" ]];;
    inventory) [[ "$rc" != 0 && ! -e "$tmp/$gate/build-complete" ]];;
    extension) [[ "$rc" == 42 && ! -e "$tmp/$gate/build-complete" ]];;
    success) [[ "$rc" == 0 && -s "$tmp/$gate/build-complete" && "$(stat -c %a "$tmp/$gate/build-complete")" == 600 ]];;
  esac
done
echo 'Wheel and extension failure propagation and publication ordering passed (command fixtures).'

# Opt-in compaction must archive only the two build dependency trees after the
# real worker gates, before publishing the build marker. No existing resource
# is removed; the test's disposable command fixture is isolated.
FAIL_GATE=compact CPTR_COMPACT_RUNTIME=1 PATH="$tmp/bin:$PATH" bash "$base/oneclick/build-release.sh" "$tmp/compact" "$base/oneclick/releases.env"
[[ -s "$tmp/compact/build-complete" && -s "$tmp/compact/compact-runtime.json" ]]
[[ ! -e "$tmp/compact/computer/cptr/frontend/node_modules" && ! -e "$tmp/compact/extension/node_modules" ]]
archive="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["archive"])' "$tmp/compact/compact-runtime.json")"
[[ -d "$tmp/$archive/computer/cptr/frontend/node_modules" && -d "$tmp/$archive/extension/node_modules" ]]
[[ -d "$tmp/compact/plugin/node_modules" && -f "$tmp/compact/computer/cptr/frontend/build/index.html" ]]
echo 'Opt-in compact runtime archive and publication ordering passed.'


# Interrupt the public wrapper while its actual worker is blocked in npm.
FAIL_GATE=interrupt INTERRUPT_READY="$tmp/ready" PATH="$tmp/bin:$PATH" bash "$base/oneclick/build-release.sh" "$tmp/interrupted" "$base/oneclick/releases.env" &
wrapper=$!
for attempt in {1..100}; do
  [[ ! -e "$tmp/ready" ]] || break
  sleep 0.05
done
[[ -e "$tmp/ready" ]] || { kill -TERM "$wrapper"; wait "$wrapper" || true; exit 1; }
kill -TERM "$wrapper"
rc=0
wait "$wrapper" || rc=$?
[[ "$rc" == 143 && ! -e "$tmp/interrupted/build-complete" ]]
python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r["state"]=="finished" and r["exit_code"]==143' "$tmp/interrupted.status.json"
echo 'Public wrapper interruption and publication refusal passed.'

# A dangling staging symlink must not redirect creation or receipts.
ln -s "$tmp/absent" "$tmp/redirect"
rc=0
bash "$base/oneclick/build-release.sh" "$tmp/redirect" "$base/oneclick/releases.env" || rc=$?
[[ "$rc" == 73 && ! -e "$tmp/absent" && ! -e "$tmp/absent.status.json" ]]
mkdir "$tmp/real-parent"
ln -s "$tmp/real-parent" "$tmp/linked-parent"
rc=0
bash "$base/oneclick/build-release.sh" "$tmp/linked-parent/stage" "$base/oneclick/releases.env" || rc=$?
[[ "$rc" == 73 && ! -e "$tmp/real-parent/stage" && ! -e "$tmp/real-parent/stage.status.json" ]]
echo 'Staging symlink refusal passed.'

# Kill the public wrapper, not just its supervisor.
FAIL_GATE=hardkill INTERRUPT_READY="$tmp/hard-ready" PATH="$tmp/bin:$PATH" bash "$base/oneclick/build-release.sh" "$tmp/hardkill" "$base/oneclick/releases.env" &
wrapper=$!
for attempt in {1..100}; do
  [[ ! -s "$tmp/hard-ready" ]] || break
  sleep 0.05
done
[[ -s "$tmp/hard-ready" ]] || { kill -TERM "$wrapper"; wait "$wrapper" || true; exit 1; }
kill -KILL "$wrapper"
rc=0
wait "$wrapper" || rc=$?
[[ "$rc" == 137 ]]
sleep 5
[[ ! -e "$tmp/hard-ready.escaped" && ! -e "$tmp/hardkill/build-complete" ]]
python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r == {"state":"finished","exit_code":143,"reason":"interrupted"}, r' "$tmp/hardkill.status.json"
echo 'Public wrapper SIGKILL containment passed.'
