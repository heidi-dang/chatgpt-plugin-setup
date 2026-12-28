#!/usr/bin/env bash
set -euo pipefail
# Initial bootstrap: intentionally refuses deployment until release qualification.
if [[ "${1:-}" == --help ]]; then
  echo 'CPTR OneClick development bootstrap: --development MODE RELEASE NODE_VERSION NODE_SHA256 UV_SHA256 coordinates non-destructive Ubuntu bootstrap, unprivileged build, seal, and inactive installation without production qualification; --development-flow MODE RELEASE NODE_VERSION NODE_SHA256 UV_SHA256 runs a prebuilt-sealed unified development flow; --development-orchestrate COMMAND runs explicit development stages (build/seal/install/qualify/report); --openai-tunnel prepare RELEASE VERIFIED_ARCHIVE stages a private outbound tunnel, configure RELEASE securely enters distinct credentials and activates it, activate/status RELEASE retry or inspect; --preflight checks host; --stage DIRECTORY MANIFEST builds without activation; --prepare RELEASE TOKEN BUNDLE prepares private service artifacts; --provision-fresh-host provisions an empty development host; --resume-host-provisioning resumes the recorded host transaction; --install-development-local RELEASE prepares inactive local installation; --intelligence-tools ensure-all|verify-all installs/verifies pinned FDX and Pyright; --qualify-local tests installed local services; --initialize-host RELEASE initializes the database; --install-local-units BUNDLE installs inactive qualification units; --development-installer MODE RELEASE NODE_VERSION NODE_SHA256 UV_SHA256 runs the development-only transaction (fresh/resume/status/verify).'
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
if [[ "${1:-}" == --intelligence-tools ]]; then
  shift
  exec /usr/bin/python3 -I "$base/oneclick/language-tools-runtime.py" "$@"
fi
if [[ "${1:-}" == --asus-system-check-access ]]; then
  shift
  exec /usr/bin/python3 -I "$base/oneclick/asus-system-check-access.py" "$@"
fi
if [[ "${1:-}" == --private-tunnel-connector ]]; then
  shift
  exec /usr/bin/python3 -I "$base/oneclick/tunnel-connector-runtime.py" "$@"
fi
if [[ "${1:-}" == --openai-tunnel ]]; then
  shift
  exec /usr/bin/python3 -I "$base/oneclick/openai-tunnel-runtime.py" "$@"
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
# Public single-command development pipeline for existing Ubuntu computers.
# The legacy --development-installer entry retains its original meaning.
if [[ "${1:-}" == --development ]]; then
  [[ $# == 6 ]] || { echo 'Usage: --development fresh|resume|status|verify RELEASE NODE_VERSION NODE_SHA256 UV_SHA256' >&2; exit 64; }
  case "$2" in fresh|resume|status|verify) ;; *) exit 64 ;; esac
  shift
  exec /usr/bin/python3 -I "$base/oneclick/development-dispatcher.py" "$@"
fi
if [[ "${1:-}" == --development-orchestrate ]]; then
  case "${2:-}" in
    prepare-prebuilt) [[ $# == 5 ]] || exit 64 ;;
    publish-prebuilt) [[ $# == 4 ]] || exit 64 ;;
    build) [[ $# == 4 ]] || exit 64 ;;
    seal) [[ $# == 3 || $# == 4 ]] || exit 64 ;;
    install|qualify)
      [[ $# == 7 ]] || exit 64
      case "$3" in fresh|resume|status|verify) ;; *) exit 64 ;; esac
      ;;
    report) [[ $# == 6 ]] || exit 64 ;;
    *) exit 64 ;;
  esac
  shift
  exec /usr/bin/python3 -I "$base/oneclick/development-orchestrator.py" "$@"
fi
# Unified development-only entry for a prebuilt, sealed release. It never
# silently enables services, configures credentials or bypasses build identity.
if [[ "${1:-}" == --development-flow ]]; then
  [[ $# == 6 ]] || exit 64
  case "${2:-}" in fresh|resume|status|verify) ;; *) exit 64 ;; esac
  shift
  exec /usr/bin/python3 -I "$base/oneclick/development-orchestrator.py" development "$@"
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