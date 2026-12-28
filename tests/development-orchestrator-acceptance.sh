#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
printf 'revision=%s\n' "$(git rev-parse HEAD)"
printf 'tracked-diff-sha256=%s\n' "$(git diff HEAD --binary | sha256sum | cut -d' ' -f1)"
python3 --version
python3 tests/test_development_orchestrator.py \
  OrchestratorTests.test_exact_end_to_end_fixture_acceptance
python3 tests/test_local_qualification.py \
  QualificationTests.test_fresh_verify_status_and_no_boot_enablement
python3 tests/test_local_qualification.py \
  QualificationTests.test_cross_process_sigkill_after_start_and_resume
echo 'PASS isolated development orchestration fixture acceptance'
echo 'NOT_RUN privileged disposable-host installation/qualification with real systemd'
echo 'NOT_RUN live authenticated tunnel, ChatGPT client, browser pairing or plugin OAuth'
echo 'INCOMPLETE release and production qualification (RELEASE_QUALIFIED=false)'
