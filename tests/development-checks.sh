#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
[[ $# == 0 ]] || exit 64
printf 'revision=%s\n' "$(git rev-parse HEAD)"
printf 'tracked-diff-sha256=%s\n' "$(git diff HEAD --binary | sha256sum | cut -d' ' -f1)"
python3 --version
bash --version | head -n 1
for script in install.sh cptrctl oneclick/*.sh tests/*.sh; do bash -n "$script"; done
bash install.sh --help
rc=0
bash install.sh || rc=$?
test "$rc" -eq 78
for test in diagnostics staging service-render preparation installer-dispatch build-release-gates; do
  printf 'RUN tests/%s.sh\n' "$test"
  bash "tests/$test.sh"
done
for test in host_ports build_orchestration build_backend_scratch tunnel probe local_unit_transaction local_qualification development_orchestrator development_dispatcher local_source_bundle legacy_retirement development_toolchain_rotation toolchain toolchain_provenance cleanup_toolchain_staging resume_bundle host_provision_transaction node_runtime replit_qualification sqlite_backup sqlite_restore rollback_journal transaction_coordinator transaction_adapters legacy_journal installer_coordinator global_installer_lock database_identity; do
  printf 'RUN tests/test_%s.py\n' "$test"
  python3 "tests/test_$test.py"
done

# Artifact and transfer regression suites use unittest (no extra dependency).
printf "RUN artifact regression suites\n"
python3 -m unittest discover -s tests -p "test_artifact_*.py"
python3 tests/test_transfer_worker_lifecycle.py

# Explicitly qualify newly added capability and runtime regression suites.
for test in asus_development_access backend_test_shards build_runtime_modes compact_runtime intelligence_providers_runtime language_tools_runtime openai_tunnel_runtime release_generation_transaction terminal_recovery tunnel_connector_runtime; do
  printf 'RUN tests/test_%s.py\n' "$test"
  python3 "tests/test_$test.py"
done
