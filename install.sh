#!/usr/bin/env bash
set -euo pipefail
# Initial bootstrap: intentionally refuses deployment until release qualification.
if [[ "${1:-}" == --help ]]; then
  echo 'CPTR OneClick development bootstrap: --preflight checks host; --stage DIRECTORY MANIFEST builds without activation; --prepare RELEASE TOKEN BUNDLE prepares private service artifacts; --provision-fresh-host provisions an empty development host; --resume-host-provisioning resumes the recorded host transaction; --install-development-local RELEASE prepares inactive local installation; --qualify-local tests installed local services; --initialize-host RELEASE initializes the database; --install-local-units BUNDLE installs inactive qualification units; --development-installer MODE RELEASE NODE_VERSION NODE_SHA256 UV_SHA256 runs the development-only transaction (fresh/resume/status/verify).'
  exit 0
fi
base="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${1:-}" == --preflight ]]; then
  exec bash "$base/oneclick/preflight.sh"
fi
if [[ "${1:-}" == --stage ]]; then
  shift
  exec bash "$base/oneclick/stage.sh" "$@"
fi
if [[ "${1:-}" == --prepare ]]; then
  shift
  exec bash "$base/oneclick/prepare.sh" "$@"
fi
if [[ "${1:-}" == --configure-tunnel ]]; then
  shift
  exec python3 "$base/oneclick/configure-tunnel.py" "$@"
fi
if [[ "${1:-}" == --provision-fresh-host && $# == 1 ]]; then
  exec bash "$base/oneclick/provision-host.sh" --fresh-development-host
fi
if [[ "${1:-}" == --resume-host-provisioning && $# == 1 ]]; then
  exec bash "$base/oneclick/provision-host.sh" --resume-host-provisioning
fi
if [[ "${1:-}" == --install-local-units ]]; then
  shift
  exec bash "$base/oneclick/install-local-units.sh" "$@"
fi
if [[ "${1:-}" == --initialize-host ]]; then
  shift
  exec bash "$base/oneclick/initialize-host.sh" "$@"
fi
if [[ "${1:-}" == --install-development-local ]]; then
  shift
  exec bash "$base/oneclick/install-development-local.sh" "$@"
fi
if [[ "${1:-}" == --development-installer ]]; then
  [[ $# == 6 ]] || { echo 'Usage: --development-installer fresh|resume|status|verify RELEASE NODE_VERSION NODE_SHA256 UV_SHA256' >&2; exit 64; }
  case "$2" in fresh|resume|status|verify) ;; *) exit 64 ;; esac
  shift
  exec /usr/bin/python3 -I "$base/oneclick/installer-resource-adapters.py" "$@"
fi
if [[ "${1:-}" == --qualify-local && $# == 1 ]]; then
  exec bash "$base/oneclick/qualify-local.sh" --qualify-local
fi
if [[ "${1:-}" == --provision-dependencies && $# == 1 ]]; then
  exec bash "$base/oneclick/provision-dependencies.sh" --fresh-development-host
fi
if [[ "${1:-}" == --acquire-toolchain ]]; then
  shift
  exec bash "$base/oneclick/acquire-toolchain.sh" "$@"
fi
if [[ "${1:-}" == --bootstrap-development ]]; then
  shift
  exec bash "$base/oneclick/bootstrap-development.sh" "$@"
fi
echo 'Installation blocked: no signed, qualified zero-domain release tuple yet.' >&2
exit 78
