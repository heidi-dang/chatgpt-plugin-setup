# CPTR V1 engineering checkpoint

Baseline: f43c6cb8ca3aedc99ae3fbdad146fa023f9bb508, feat/oneclick-v1.
Resolve current HEAD with git rev-parse HEAD before resuming.
Existing bootstrap run 51787485960 passed at baseline; runtime run 51787485950 has a failed job 160100886216. Inspect logs before remediation.
Run offline checks: bash tests/development-checks.sh (unprivileged).
Host integration and official tunnel download remain separate mandatory CI steps.
Evidence is revision-specific; never reuse a passing result after relevant changes.
Outstanding: unified provisioning, trusted toolchain, sandbox, authenticated tunnel, Workbench persistence, backup/restore and upgrade/rollback.
No production deployment, main changes, additional spending or scheduled automation authorized.
