#!/usr/bin/env bash
set -euo pipefail
# Build immutable source trees as an unprivileged account; never activate them.
[[ $# == 2 ]] || { echo 'Usage: build-release.sh STAGING_DIRECTORY RELEASE_MANIFEST' >&2; exit 64; }
[[ "$(id -u)" != 0 ]] || { echo 'Build must not run as root' >&2; exit 77; }
stage="$(realpath -m -- "$1")"
manifest="$2"
helpers="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ ! -e "$stage" ]] || { echo 'Staging directory already exists' >&2; exit 73; }
read_sha() {
  local value
  value="$(sed -n "s/^$1=//p" "$manifest")"
  [[ "$value" =~ ^[0-9a-f]{40}$ ]] || return 65
  printf '%s' "$value"
}
backend="$(read_sha BACKEND_SHA)"
plugin="$(read_sha PLUGIN_SHA)"
extension="$(read_sha EXTENSION_SHA)"
for cmd in git uv npm node java javac python3; do command -v "$cmd" >/dev/null || exit 69; done
[[ "$(javac -version 2>&1)" == javac\ 17.* ]] || { echo "Java 17 JDK required" >&2; exit 69; }
case "${CPTR_COMPACT_RUNTIME:-0}" in
  0|1) ;;
  *) echo 'CPTR_COMPACT_RUNTIME must be 0 or 1' >&2; exit 64 ;;
esac
umask 077
mkdir -m 700 -- "$stage"
# A parent's default POSIX ACL overrides umask on child creation. Remove
# inherited ACLs only from this newly created, private, builder-owned root
# before Git or UV can create descendants; never relax the seal verifier.
python3 -I - "$stage" <<'PYACL'
import errno, os, stat, sys
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError("New stage must be private and builder-owned")
    for name in ("system.posix_acl_default", "system.posix_acl_access"):
        try:
            os.removexattr(fd, name)
        except OSError as exc:
            if exc.errno not in (errno.ENODATA, errno.ENOTSUP):
                raise
    os.fchmod(fd, 0o700)
finally:
    os.close(fd)
PYACL
# UV may create its installation root with its own directory mode. Supply
# a newly created private root instead; it remains subject to strict scans.
mkdir -m 700 -- "$stage/python-runtime"
checkout() {
  git init -q "$2"
  git -C "$2" remote add origin "$1"
  git -C "$2" fetch --depth=1 origin "$3"
  git -C "$2" checkout --detach FETCH_HEAD
  [[ "$(git -C "$2" rev-parse HEAD)" == "$3" ]]
}
if grep -Eq '^(LOCAL_SOURCE_BUNDLES|BACKEND_BUNDLE_SHA256|PLUGIN_BUNDLE_SHA256|EXTENSION_BUNDLE_SHA256)=' "$manifest"; then
  # Explicit root-controlled local-development source bundles only. There is
  # no fallback to remote sources if bundle identity validation fails.
  /usr/bin/python3 -I "$helpers/local-source-bundle.py" "$manifest" backend "$stage/computer"
  /usr/bin/python3 -I "$helpers/local-source-bundle.py" "$manifest" plugin "$stage/plugin"
  /usr/bin/python3 -I "$helpers/local-source-bundle.py" "$manifest" extension "$stage/extension"
else
  checkout https://github.com/heidi-dang/computer.git "$stage/computer" "$backend"
  checkout https://github.com/heidi-dang/chatgpt-computer-plugin.git "$stage/plugin" "$plugin"
  checkout https://github.com/heidi-dang/chatgpt-chrome-extension.git "$stage/extension" "$extension"
fi
[[ "$(node -p 'process.versions.node.split(".")[0]')" == 22 ]] || { echo 'Node 22 required' >&2; exit 69; }
(cd "$stage/computer" &&
 npm ci --prefix cptr/frontend &&
 npm --prefix cptr/frontend run build:clean &&
 UV_LINK_MODE=copy UV_PYTHON_INSTALL_DIR="$stage/python-runtime" UV_PYTHON_PREFERENCE=only-managed uv sync --frozen --all-extras --group dev &&
 bash "$helpers/run-backend-build-tests.sh" "$stage/computer" &&
 uv build --wheel --out-dir "$stage/wheels" &&
 python3 -I "$helpers/verify-wheel.py" "$stage/computer" "$stage/wheels" &&
 UV_LINK_MODE=copy uv pip install --python .venv/bin/python --no-deps --reinstall "$stage"/wheels/*.whl &&
 python3 -I "$helpers/normalize-build-runtime-modes.py" "$stage" &&
 (cd "$stage" && computer/.venv/bin/cptr --help))
(cd "$stage/plugin" && npm ci && npm run typecheck && npm test && npm run build && CPTR_BACKEND_REPO="$stage/computer" CPTR_EXTENSION_REPO="$stage/extension" npm run check:cross-repo-contract)
(cd "$stage/extension" && npm ci && npm run check)
# Optional local-development compact layout: retain generated build-only
# dependency trees in a separate private archive, before sealing. The runtime
# still includes all source, wheel, frontend build, plugin dependencies and
# extension distribution; default packaging is unchanged.
if [[ "${CPTR_COMPACT_RUNTIME:-0}" == 1 ]]; then
  /usr/bin/python3 -IB "$helpers/compact-runtime.py" "$stage"
fi
python3 -I - "$stage" "$backend $plugin $extension" <<'PYMARKER'
import os
import sys
fd = os.open(os.path.join(sys.argv[1], "build-complete.pending"),
             os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
with os.fdopen(fd, "w") as stream:
    os.fchmod(stream.fileno(), 0o600)
    stream.write(sys.argv[2] + "\n")
    stream.flush()
    os.fsync(stream.fileno())
PYMARKER
