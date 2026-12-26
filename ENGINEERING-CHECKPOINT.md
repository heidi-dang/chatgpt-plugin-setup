# CPTR V1 engineering checkpoint

Development-qualified baseline: e1fac7e057a24fad33dada9851d0e4defe3c6851, feat/oneclick-v1.
Tree: 6fb44f641b35d19d1e508ca0a344301321f20993.
Resolve current HEAD and worktree fingerprint before resuming; this evidence applies to the baseline, not subsequent source changes.

## Verified development evidence
- OneClick bootstrap checks: run 51801221289, Ubuntu 22.04 and 24.04 passed.
- Cross-repository development build: run 51801221228, jobs 160144662941 and 160144663352 passed.
- Both jobs: 313 plugin tests and five real backend bootstrap integration tests passed; two installations succeeded, authenticated MCP discovery passed, backend and MCP active. No boot enablement or tunnel activation.
- Replit reported PYTHONDONTWRITEBYTECODE=1 bash tests/development-checks.sh exit 0, five shell suites and 43 Python tests; clean isolated checkout. This is agent-reported evidence.
- Prior exit 65: root-owned .prepare.lock mode 0666; corrected to 0600 with ownership/inode checks.
- Nonblocking warnings: first MCP readiness probe failed then succeeded; Ubuntu 22.04 snapd RestartMode warning; checkout action Node 20 deprecation.

## Open pre-production findings
- PRE-01: bootstrap-development.sh refuses existing /opt/cptr-toolchain when host journal absent. Interruption after install-toolchain.sh publication and before host journal creation cannot automatically resume. Do not delete or adopt an unverified toolchain. Design durable digest-bound toolchain publication/recovery and regression tests.
- PRE-02: journal-present branch resumes host provisioning without checking requested toolchain version/digests. Require validated provenance and fail closed on mismatch.
- PRE-03: probe-mcp.py suppresses exception classification. Investigate startup timing using sanitized error categories, retain authentication checks and bounded retries.
- PRE-04: real VPS interruption, reboot, backup/restore, upgrade/rollback, sandbox, public OAuth/tunnel, Workbench persistence and live clients remain unqualified. Follow VERIFICATION.md; no production certification from CI alone.

## Fresh disposable Ubuntu VPS acceptance protocol (not executed)
1. Obtain explicit target/access approval for an existing isolated Ubuntu 22.04 or 24.04 VM; no purchase. Inventory OS, architecture, disk, clock, services, ports, existing data, source tuple, trusted digests and clean worktree. Stop on foreign resources. Capture sanitized evidence.
2. Run unprivileged bash tests/development-checks.sh; verify exact-SHA bootstrap and full-build workflows. Stage trusted root-owned installer source. Follow install.sh help and pinned release/toolchain instructions; never paste credentials into chat.
3. Exercise fresh bootstrap and final-path build/install; repeat install before activation. Record journal phase, ownership/modes, token inode and database identity without printing token or hash. Verify no duplicate identity or units. On separate disposable fixtures interrupt after toolchain publication, account/directory publication, token staging and unit publication; resume only through validated supported paths. PRE-01/PRE-02 must be closed before claiming whole-bootstrap recovery.
4. Run sudo bash oneclick/qualify-local.sh --qualify-local; check systemctl is-active cptr-backend.service cptr-mcp.service and authenticated discovery; inspect sanitized journal diagnostics. Verify loopback binding and unauthorized request rejection. Do not activate tunnel or enable services at boot under current approval.
5. Reboot test requires explicit disposable-host access and approved boot enablement procedure; capture before/after unit state, persistent identity, data and Workbench state. Existing local qualification intentionally does not enable boot persistence. Do not claim automatic restart until tested.
6. Back up consistent SQLite data and matching encryption/signing keys using secure storage; restore only to isolated destination, verify identity and integrity. Rehearse rollback to independently qualified compatible tuple, stop test services, restore approved configuration, requalify; no guessed down-migrations, credential rotation or deletion of user data. Capture RPO/RTO observations, not estimates presented as results.
7. Public canary OAuth/DCR/PKCE, tunnel, actual ChatGPT desktop/iOS and optional extension require separate scoped authorization and evidence per VERIFICATION.md. Keep production traffic unchanged.
8. Record exact commands, exit codes, revisions, environment, sanitized output and PASS/FAIL/BLOCKED for each gate. No merge, production deployment, spending, secret disclosure or scheduled automation authorized.

## Resume
Implement PRE-01/PRE-02 with durable ownership/provenance and interruption/conflict regressions; investigate PRE-03 without weakening readiness. Run bash tests/development-checks.sh and both mandatory exact-SHA workflows. Replit Free Mode testing only. Real VPS access is not established; do not claim operational tests ran.

## Implementation follow-up
Toolchain provenance and resume changes introduced; exact-SHA testing pending. Concurrency and startup diagnostic regression coverage still outstanding. Do not certify production.

## Remediation verification — 5b7aacaca36c01c60b6b70beea66c1567747e74d
- PRE-01/PRE-02: atomic tree provenance and digest-bound resume implemented at a503532b; lock hardening and additional regressions at 5b7aacaca36c01c60b6b70beea66c1567747e74d. Unit tests pass; privileged end-to-end publication/recovery remains open.
- PRE-03: sanitized diagnostics implemented and regression-tested. Both integration logs show transport unavailable or timed out, then authenticated discovery succeeds approximately two seconds later. No authentication or readiness gate relaxed.
- Bootstrap workflow 51802720073: jobs 160149419876 (22.04), 160149419595 (24.04) passed. Offline suite includes five provenance tests and two probe tests.
- Integration workflow 51802720113: jobs 160149419638 (22.04), 160149419985 (24.04) passed; each 313 plugin tests, five backend integration tests, authenticated discovery and local qualification. No boot enablement or tunnel activation.
- Replit Free Mode reported clean a503532b05fec7e20477c48d841948fde7bf5832, PYTHONDONTWRITEBYTECODE=1 bash tests/development-checks.sh exit 0 (five shell suites, 46 Python tests), python3 tests/test_toolchain_provenance.py exit 0 (three tests). No edits or paid usage reported. This is prior-revision agent evidence.
- Coverage gap: full-build CI copies runner Node directly into /opt/cptr-toolchain/bin/node, bypassing archive acquisition, provenance sealing and privileged publication. Add an isolated privileged integration gate for actual install-toolchain.sh, verified resume, mismatch, interrupted publication and concurrent invocations. Do not replace existing gates. Real VPS reboot, restore, rollback and public/client qualification remain open.
- Documentation-only follow-up requires its own exact-SHA CI evidence. No production certification, merge, deployment or spending authorized.

## Privileged integration follow-up
At 0a146ce4 all four CI jobs passed (bootstrap 51803871445, integration 51803871459). Synthetic archive publication exercised in private mount namespace on both Ubuntu versions. Added SIGKILL boundary tests and bounded lock fixture; new exact-SHA results pending. Full bootstrap resume and vendor archive qualification remain open.

## Recovery gate follow-up
3848d510: both bootstrap jobs 160156455234 and 160156455457 passed actual SIGKILL boundary tests. Full build still running at observation. Added actual bootstrap resume dispatch with mocked host journal/provisioning boundary, digest/version/tampering rejection; not equivalent to full real-host resume. New CI pending.

## Real host resume integration follow-up
ba34c51a bootstrap CI 51805112866 passed both OS; Replit Free Mode exact SHA reported five shell suites and 49 Python tests passed, syntax exit 0, clean checkout. Full build 51805112859 running at observation. Added unified bootstrap against real committed host journal/accounts and synthetic toolchain in private mount namespace; exact-SHA CI pending. Interrupted account recovery through unified bootstrap and real VPS power-loss qualification remain open.

## Actual account interruption gate
48ce5b26 bootstrap jobs 160157895449 and 160157895692 passed actual committed-host resume. Full build 51805388455 running at observation. Added real groupadd/useradd SIGKILL recovery and foreign account attribute rejection on disposable CI, with journal phase and UID/GID assertions. Exact-SHA execution pending; no production qualification.

## DUR-01–03 / TST-01 follow-up (pending validation)
- Baseline: da770efa5d2408ec64830d392d17cf12a4a7eca3, branch feat/oneclick-v1. Existing provenance sealing fsyncs regular files, manifest and staged directories; publication now uses Linux renameat2(RENAME_NOREPLACE) and fsyncs /opt.
- Exact UV version required (uv 0.12.10); negative suffix fixture added to privileged CI.
- Mount namespace exit cleanup checks unmount success before deleting fixtures; publication interruption test moved from mv to Python publication.
- **Unverified:** Replit Free Mode, offline suites, Ubuntu 22.04/24.04 privileged workflow and full-build exact-SHA jobs must all pass. Do not certify production or merge.

## Exact-SHA verification — 040b83d94058eab8a222844ed47085c6cd2c2e77
- Both workflows completed successfully: bootstrap 51807272367 (jobs 160163915581, 160163915847), full build 51807272429 (jobs 160163915879, 160163915561). Ubuntu 22.04 and 24.04. All four job logs inspected; no failed jobs. Official tunnel qualification runs on 24.04 only by existing design.
- Offline suite: 50 Python tests per OS (3+2+9+5+6+1+18+6), five shell suites, syntax and installer dispatch checks. Both logs record revision 040b83d94058eab8a222844ed47085c6cd2c2e77 and empty tracked diff SHA256 e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855. Untracked fingerprint not emitted.
- Full build per OS: 1494 backend tests passed, 2 skipped, 160 subtests passed; 313 plugin tests passed; 5 backend bootstrap integration tests passed. Local qualification and authenticated MCP discovery passed after initial readiness timeout. No boot enablement or tunnel activation.
- Replit workspace 6b59ba5a-c3b0-4e5e-a86a-243d8276f4cc located by listing apps and inspecting directories cptr-v1-recovery-lab and cptr-v1-recovery-lab-git. Current connector exposes file inspection and Agent prompts, not direct shell or a verifiable Free Mode/no-charge selector. No paid Agent request submitted. Exact-SHA Replit command not run: PYTHONDONTWRITEBYTECODE=1 bash tests/development-checks.sh. Requires confirmed no-charge execution access.
- Main observed unchanged at b31cb744e6604596ecc48a353b5de3bd1ee18de6. Documentation-only follow-up changes revision; prior CI applies to tested source SHA above, not the new documentation commit. Mandatory Replit and any real VPS qualification remain open; no release certification.

## Durability and fixture ownership follow-up
- Baseline 639c4a383c7038283cd1fc41db16f11310b37b20: Replit Agent reported development checks exit 0, five shell suites and 50 Python tests, targeted provenance six tests exit 0, clean checkout. Bootstrap CI 51808330553 both OS passed. Full-build CI not present on documentation-only SHA.
- Publication now syncs both parent directories after cross-directory rename; regression asserts both calls. Namespace cleanup tracks successful owned mounts and refuses recursive deletion if unmount fails or fixture bind mounts remain. UV grammar unchanged pending vendor evidence. New exact-SHA checks pending; no release certification.

## Batch A — mount ownership injection and UV investigation (pending exact-SHA CI)
- Baseline branch feat/oneclick-v1 at f46afcf0db8f7231cfd44433b2edc3b1ddb85f5a; verified GitHub ref and root AGENTS.md. Main is outside the scope of the changes.
- Fixture-mount regression binds a nested source directory and invokes the actual EXIT cleanup function in an isolated subshell. It requires cleanup to refuse removal while a nested mount exists, preserves the sentinel, unmounts only the test-created bind, and checks the preserved source. The production cleanup now checks nested mounts before recursive fixture deletion even after private /opt teardown.
- uv release 0.12.10 is a real upstream version (Astral uv 0.12.x changelog and tagged release); no authoritative evidence establishes that a permissive version suffix is safe for the approved digest. Keep exact 'uv 0.12.10' comparison; current synthetic negative suffix regression remains.
- Pending: confirm GitHub's new commit SHA, inspect both pushed workflows/jobs/logs and exact revision, execute privileged namespace regression on both Ubuntu runners. No local or Replit test executed in this batch. No real VPS, production deployment, merge, tunnel activation or billing authorised.

## Batch A exact-SHA verification and fail-closed follow-up
- d9bb6d314bdf032b7b85d95315b4d7879b88b232: bootstrap 51811145529 and full build 51811145596 completed successfully on both Ubuntu versions. Both full-build logs retrieved; each 1494 backend tests passed, 2 skipped, 160 subtests passed; authenticated MCP discovery and both active services confirmed. No boot enablement or tunnel activation.
- Confirmed fixture cleanup fail-open on findmnt failure. Require successful nonempty enumeration and no matching mount before removal; fixed safe /tmp fixture prefix and added partial-output failure injection with sentinel preservation. Exact-SHA CI pending.
- Publication fsync recovery and genuine digest-pinned UV binary output still require qualification. Replit not invoked; real-host gates remain open.

## Publication recovery follow-up
- Baseline 27b44c4377d651d7abf09ce49db9c387148f8d0c: bootstrap 51812262666 jobs 160179789617 and 160179790089; full build 51812262759 jobs 160179789729 and 160179790033. All four completed successfully and logs inspected. Per full-build OS: 1494 backend tests passed, 2 skipped, 160 subtests, 313 plugin tests, 5 bootstrap tests; authenticated MCP and local qualification passed.
- Bootstrap now uses validated recovery that re-syncs regular files, manifest, directories and destination parent before provisioning. Regression injects errors at both parent sync boundaries after actual rename, rejects persistent recovery failure and mismatched provenance, and checks successful retry. This is not real power-loss proof; exact-SHA CI pending.
- Genuine UV output remains unqualified; strict version check unchanged. No Replit or real-host tests in this batch.

## Bootstrap recovery integration follow-up
- fab90cb7ca6922f75450e8e023a9ed47b63ba018: bootstrap 51813484430 jobs 160183667018 and 160183667296 passed, 51 Python tests per OS including eight provenance tests. Full build 51813484494 running at observation; unfinished log returned 404.
- Privileged synthetic fixture now injects actual os.fsync failure on /opt during recovery, requires two failed bootstrap attempts without host dispatch, verifies retained provenance, then exercises existing successful retry. Host provisioning boundary remains mocked. New exact-SHA CI pending.
- Source-parent power-loss recovery and genuine UV output remain open; no Replit or real-host execution.

## Replit qualification harness
- 41337fe21f14d60395819de00c44d8a4136a5499: bootstrap 51814297061 and full build 51814297069 passed both OS; logs verified persistent fsync rejection twice and successful retry, 1494 backend tests, 313 plugin tests, authenticated MCP and local qualification per OS. Added non-mutating Replit offline harness with explicit incomplete exit 78. No Replit execution; privileged and live gates remain open.

## Qualification harness regression
- Baseline 93cb63bee31d4a9fca21070b3c3b76cf92222b88 workflows 51815451981 and 51815451983 completed successfully (workflow metadata verified). Added isolated Git fixture tests to offline CI and fail-closed git status handling. New CI pending. No Replit execution.

## Reserved qualification status and provenance regression
- Baseline ac1a847e944e32167f9d3109e8343c6b437f908c bootstrap 51816572880 passed both OS, five harness tests each. Reserve exit 78 for successful offline checks; add tracked dirty and collision tests, lock owner/link/replacement tests, reuse manifest-validated snapshot. Source-parent cleanup and genuine UV remain open. New CI pending.

## DUR-04/DUR-05 staging removal remediation — implementation candidate
- Source baseline: feat/oneclick-v1 @ 727c77bb1d425bb47747a714fdfd7c23b1ffeba8; main initially b31cb744e6604596ecc48a353b5de3bd1ee18de6.
- Replace unconditional EXIT rm -rf with identity/owner/perms/mount-checked symlink-safe removal followed by fsync of the open /opt directory fd. Fail closed when mount enumeration or cleanup fails; retain primary failure status, propagate cleanup errors after otherwise successful install and print success only after cleanup.
- Add seven offline cleanup regressions and privileged fixture injections for cleanup fsync failure, primary status preservation and success-message ordering. Keep strict uv 0.12.10 and SHA-256 pinning unchanged.
- **Validation pending at checkpoint authoring:** branch update, exact-SHA CI and full remote privileged integration. Local isolated cleanup unit tests passed (7); this is not a real /opt installation test. No Replit/real VPS/deployment/merge authorised. UV upstream qualification and live gates remain open.

## DUR-04/DUR-05 exact-SHA CI remedial observation
- Commit a373d32863d374b0e4152ddeecfc6ddc953ced0d triggered bootstrap run 51818290040; Ubuntu 22.04 job 160199068764 and Ubuntu 24.04 job 160199068575 both failed in privileged toolchain test only. Both ran seven new offline cleanup tests successfully and emitted 'Staging cleanup fsync failure, original status and delayed success tested'. The failure was fixture-only: existing `mkdir "$tmp/hooks"` collided with newly created hooks directory. Replace with idempotent `mkdir -p` and rerun exact-SHA CI; do not claim the previous SHA passed. Cross-repository run 51818290042 was still active at inspection.

## DUR-04/DUR-05 verified baseline and official UV qualification
- db6679391847a51cef6e9b9be37123272c1fe108: bootstrap 51818366526 and full build 51818366390 passed both Ubuntu versions; all four logs inspected. Cleanup fault injection and local authenticated qualification passed. No boot enablement or tunnel activation. Main verified unchanged.
- Official Astral release API reports x86_64 GNU archive SHA256 173d95a0c32d18c896c46ba6fafbf3cf9c14ab74b033f81b76c883ef492a976b. Local curl failed DNS (exit 6); archive bytes not locally verified. Add unprivileged official archive acquisition, digest verification, production extraction and exact version check on both existing CI runners. No production pin or version grammar changed. New exact-SHA CI pending. Replit and real VPS gates remain open.

## Genuine UV compatibility remediation
- 2481ee685342cfad31088603d6e343141e5f5ae1 bootstrap 51819614407 failed only official UV assertion on jobs 160203262105 and 160203262454. Both verified pinned archive digest and extracted actual binary; output was exactly uv 0.12.10 (x86_64-unknown-linux-gnu). Existing privileged durability tests passed. Cross-build 51819614374 in progress at inspection.
- Share exact version validator between production installer and official qualification; permit existing bare version and exact native GNU target suffix only. Add privileged negative version, foreign target, musl and trailing-text fixtures and exercise positive genuine-format fixture. ARM64 format inferred, not qualified. Digest verification unchanged. New exact-SHA CI pending; no local full suite or real VPS executed.

## UV compatibility verified and portable fixtures
- 6508499fdb4eee7b8e04c8cdf3763a54dd595499: bootstrap 51819755519 and cross-build 51819755470 completed successfully; all four job logs inspected. Genuine x86_64 UV digest, execution and strict validation passed both OS; privileged synthetic publication and local qualification passed. Main unchanged.
- Make privileged fixtures native-architecture aware and select official UV archive and fixed publisher-reported digest by native architecture. ARM64 digest 9ff6b9d4665edcdd3a88dcc73cd1eb641754deb927f14e8c62ebfde6bf4f5f5e from official release API. No additional runner or spending authorized; ARM64 execution remains unverified. Genuine Node archive qualification requires independently established digest; no pin invented. New exact-SHA CI pending.

## Genuine full-toolchain qualification candidate
- efd153807277c0212fe51b516ad2f529c9fbe143 bootstrap 51820927579 passed both OS; logs inspected. Cross-build 51820927569 running. Main unchanged.
- Node official release blog https://nodejs.org/en/blog/release/v22.14.0 and publisher repository https://github.com/nodejs/nodejs.org/blob/main/apps/site/pages/en/blog/release/v22.14.0.md publish signed checksum text. Test-only Node 22.14.0 selected; signature not independently checked. Fixed x64 and arm64 digests recorded in tests/official-toolchain.sh. Use production acquisition in private /opt tmpfs, check exact Node output, strict UV output, provenance verification/recovery and wrong-digest rejection. Existing runners only. No production pin change. Native ARM64 and Replit no-charge execution remain unverified; connector has no direct shell or explicit Free Mode selector. New CI pending.

## Genuine toolchain verified; Replit synchronization pending
- a1aaaafeba97c80fb218bab9d160175e747fe34a bootstrap 51821034259 passed Ubuntu 22.04 job 160207790598 and Ubuntu 24.04 job 160207790929. Both logs explicitly confirm genuine Node and UV acquisition, publication, provenance and recovery. Cross-build 51821034218 still running at inspection. Node 22.14.0 is a test fixture, not a production recommendation; native ARM64 and publisher signature verification remain open.
- Replit workspace 6b59ba5a-c3b0-4e5e-a86a-243d8276f4cc, directory cptr-v1-recovery-lab-git: read-only comparison found seven absent files: oneclick/check-uv-version.sh, oneclick/cleanup-toolchain-staging.py, tests/official-toolchain.sh, tests/official-uv.sh, tests/replit-qualification.sh, tests/test_cleanup_toolchain_staging.py, tests/test_replit_qualification.py. Configured Node 24 and Python 3.13; actual runtime and HEAD unknown. No Agent invocation or file edits.
- Manual synchronization procedure (not executed): confirm no-charge shell allowance, cd cptr-v1-recovery-lab-git; require expected origin heidi-dang/chatgpt-plugin-setup, branch feat/oneclick-v1, clean git status including untracked files; git fetch --no-tags origin feat/oneclick-v1; require FETCH_HEAD equals explicitly selected target SHA and git merge-base --is-ancestor HEAD target succeeds; git merge --ff-only target; verify HEAD and clean status again. Run PYTHONDONTWRITEBYTECODE=1 bash tests/replit-qualification.sh target; require PASS offline regression, exit 78 and unchanged clean checkout. No push, reset, paid execution or production qualification. Stop on mismatch.

## Batch A: SQLite snapshot primitive
Pinned backend cptr/utils/db.py uses WAL and DB_FILE. Added non-root, owner-only single-database SQLite online backup with private destination directory, integrity check, file and directory fsync and atomic no-overwrite hard-link publication. Six isolated regression cases added to existing offline CI. No live data touched. This is plaintext database-only backup, not encrypted full-host backup, restore or rollback. Exact-SHA CI pending; post-publication fsync failure may leave a complete visible snapshot and requires inspection before retry. Source directory must be trusted by the database owner. Replit remains pending.

Batch A baseline 8e4f20b: workflows 51821778023 and 51821778060 passed all four jobs; six SQLite tests passed on both Ubuntu versions, cross-build local qualification passed. Follow-up rejects destination aliases of SQLite source sidecars (including absent rollback journal), tests post-publication directory fsync failure and no-overwrite retry. Exact follow-up CI pending. Trusted source directory assumption remains; real power loss not exercised.

## Batch A acceptance — CLOSED (database snapshot scope only)
Verified implementation SHA 5ce900161aeae721009c5f7f10d647ae1e23a185, tree 219c02c0fc6e8f82aa03a932ccfcc3de0a5c1ffb. Bootstrap run 51822880577 jobs 160213679392 (Ubuntu 22.04) and 160213679808 (Ubuntu 24.04) both success; logs explicitly report eight SQLite tests OK on each (0.040s and 0.024s). Cross-build run 51822880559 jobs 160213679112 and 160213679557 both success; local qualification passed without boot enablement or tunnel activation. Main verified b31cb744e6604596ecc48a353b5de3bd1ee18de6. No confirmed failures requiring further remediation. This closes isolated SQLite snapshot acceptance only, not production backup qualification. Plaintext, trusted source directory, no physical power-loss evidence, restore/rollback and encrypted full-host backup remain open. Batch B not started. This evidence-only commit does not change tested implementation; its own CI is separate.

## Batch B isolated restore candidate
Pinned backend migration 0046 and config model inspected. Reuse snapshot publication with prepublication validator: exact migration revision, required critical tables/columns and foreign key check. Restore requires empty private directory outside /var/lib/cptr; no live replacement or activation. Nine isolated fixture tests integrated into existing CI. Schema checks are partial, not full schema equivalence or authenticity; trusted owner-controlled paths required. Exact-SHA CI pending; no physical power loss or actual backend restore yet. Batch C not started.

Batch B baseline 5bab1a70: bootstrap 51823842737 jobs 160216761008 and 160216761441 passed, logs show eight backup and nine restore tests OK on each. Cross-build 51823842563 in progress. Add genuine pinned backend migration-generated database round-trip to existing disposable cross-build harness as cptr user, compare full sqlite_master schema and fixture value, integrity and FK checks, permissions. This verifies schema preservation, not exhaustive schema rejection. New exact-SHA CI pending; no live restore.

Batch B 26a209a: bootstrap 51824117918 passed both OS (8 backup + 9 restore tests each). Cross-build 51824117973 failed both jobs 160217619922 and 160217620452 at integration line 33, after schema comparison. Local isolated SQLite JSON column reproduction stored string 42 as integer 42 and preserved integer storage through backup. Correct fixture to assert source value and storage class, then exact restored equality; no integrity or schema gate removed. New exact-SHA CI pending. Batch B open.

## Batch B acceptance — CLOSED (isolated database restoration scope)
Verified implementation d228f394d3bb681c70fd998d5caf6b339aae3aa3, tree 2d79a26fbfb29f5d27b5987c0488e5e47021a939. Bootstrap 51825226303 jobs 160221140487 (Ubuntu 22.04) and 160221140969 (Ubuntu 24.04) completed success; actual logs report 8 backup and 9 restore tests OK each (34 executions). Cross-build 51825226240 jobs 160221140544 (22.04) and 160221140254 (24.04) completed success; both logs explicitly report Genuine pinned backend SQLite backup/restore round trip passed and Local qualification passed; no boot enablement or tunnel activation performed. Main verified b31cb744e6604596ecc48a353b5de3bd1ee18de6. Prior fixture failure resolved by corrected integration execution. Scope: isolated database-only restoration, partial compatibility rejection, full schema preservation on genuine fixture, trusted owner-controlled paths. No live restore, encrypted full-host backup, physical power-loss or production qualification. Batch C not started. Evidence-only commit does not change tested implementation; separate CI not yet inspected.

## Batch C1 implementation candidate — isolated durable rollback primitive
- Baseline feat/oneclick-v1 @ f188545c905ac05a09e426e2465aa22ac5e15946; Batch A/B historical closed scopes remain unchanged.
- Add oneclick/rollback-journal.py: unprivileged private-directory single-file transaction using exclusive flock, journal atomic replace/fsync, validated state transitions, ownership/inode/content digest checks, no-overwrite publication and fail-closed resumable rollback. This is **isolated file publication**, not live host provisioning rollback, account rollback, SQLite restore or full host recovery.
- Add tests/test_rollback_journal.py (18 isolated tests): publication, commit protection, pre/post-publish interruption, interrupted rollback, malformed journal and transition, foreign replacement/in-place mutation, symlinks and directory trust. Integrate existing tests/development-checks.sh, inherited by existing Ubuntu 22.04/24.04 bootstrap CI. Tests executed locally under unprivileged `nobody`: 18 OK; full repository suite and exact-SHA CI pending until commit. No live data or production changes.
- Limits/open: C2 orchestration and multi-resource rollback integration, system account ownership in host-level rollback, physical power-loss and race-resistance under hostile same-UID mutation require separate qualification. Preserve main, existing gates and prohibit activation/deployment.

## Batch C1 recovery completeness correction (supersedes preceding candidate counts)
- Add explicit roll-forward of durable `committing` phase, committed staging cleanup, and fail-closed verification of committed target identity/content. Recovery command `--recover` chooses rollback for precommit states and commit completion for durable commit intent. Four additional offline regressions bring C1 total to 18, executed locally under unprivileged `nobody`: 18 OK. Exact-SHA CI pending for this correction. Prior implementation 5c11e51150a0fa67299b1bc42431501ab9300998 passed bootstrap checks on both Ubuntu versions but is superseded; cross-build from that SHA may still be running. No live operation or merge authorised.

## Batch C1 acceptance — isolated rollback journal scope closed
- Tested implementation: fe67dc641109ba00b5bf7af941769bc69823193c. Bootstrap run 51827109432 completed success on Ubuntu 22.04 (job 160227161992) and 24.04 (job 160227161601); both logs explicitly report 18 rollback journal tests OK (36 executions).
- Cross-build run 51827109366 completed success on Ubuntu 22.04 (job 160227161467) and 24.04 (job 160227161011). Both logs confirm genuine pinned backend SQLite backup/restore round trip and local qualification without boot enablement or tunnel activation.
- Main verified at b31cb744e6604596ecc48a353b5de3bd1ee18de6 before evidence-only commit. No remediation required by these CI results. Acceptance applies only to the documented isolated C1 primitive; C2 orchestration, multi-resource/host rollback, hostile same-UID races and physical power-loss qualification remain outside this closure. No merge, deployment or live data changes authorized.
- This documentation-only commit records implementation-SHA evidence; its own CI is separate and not yet verified.

## C2 isolated coordinator candidate
Baseline 6e9e8461e3709898504dbdf2927162c3cbf9ea46. Add private multi-file coordinator using deferred C1 publications and durable global commit/rollback decision. Add 17 interruption scenarios plus four earlier C2 regressions. No host/account/database adapters or installer integration yet. Version 1 journals rejected fail-closed; migration remains open. Exact-SHA CI pending. No live operations authorized.

C2 hardening: baseline cae0fbf47cb3a5619a27182943192bfacbdd50bf bootstrap 51828324976 passed both OS (22 journal + 17 coordinator tests each). Add cooperative parent guard and 11 boundary regressions; not a hostile same-UID security boundary. Global commit recovery synchronizes parent journal directory before child commit. Legacy migration and host adapters remain open. New CI pending.

C2 continuation: add isolated development bundle adapter (four private files, no systemd or host mutation), eight distinct regression cases, unconditional cooperative child namespace guard, complete journal writes and rollback directory synchronization. Legacy v1 journals explicitly rejected because historical directory identity cannot be reconstructed safely; no automatic migration. Adapter integration tests and host/database resume-only adapters remain open. New CI pending.

C2 isolated installer CLI integration: baseline f412316d530694fd1f408b44bd5aed09c4286965 bootstrap 51828616398 passed 22 journal and 36 coordinator tests on each Ubuntu runner. Add seven actual adapter/CLI fixture tests to development checks, reject nested workspace/bundle and hardlinked input. Host/database resume-only integration and legacy recovery qualification remain open; no live mutations. Exact-SHA CI pending.

C2 resume adapters: baseline 4a2f01292d47083907766203558ec4d7fdaae533 bootstrap 51828791105 passed 65 relevant tests per OS. Add explicit host resume/verify delegation and read-only isolated SQLite snapshot qualification with six regression cases. Host tests use mocks, database tests synthetic real SQLite. No automatic legacy migration or live recovery performed. Latest CI pending; acceptance open.

C2 qualification: remove SQLite immutable flag, check snapshot metadata and directory after validation; add post-decision qualification contract and three tests. Independent host verification only, no implicit privileged resume. Legacy migration remains prohibited; final audit and CI pending.

C2 legacy qualification: exact baseline ac96d8bc462acc1a00992192b81e68fa1caffa2f bootstrap 51829092864 passed 74 relevant tests per OS. Historical v1 schema inspected at fe67dc641109ba00b5bf7af941769bc69823193c; seven synthetic phase fixtures assert fail-closed recovery/rollback/commit without changing journal or target. No automatic migration. Re-sync terminal rollback decision on retry. Cross-build and latest CI pending; full assertion audit remains open.

C2 audit: baseline bootstrap jobs 160233914966/160233915245 passed 81 relevant tests each. Bind preallocated child IDs in coordinator schema v2, reject old coordinator manifests fail closed, restrict cooperative authorization to owning thread, synchronize workspace before intent and terminal child rollback on retry, consolidate standalone commit recovery. Two new regressions and adjusted fsync injection preserve intent boundary. Full assertion audit and latest CI pending.

C2 baseline 9306c25aa2ef92f58ba2f756a1186babd0a2efdc: bootstrap 51829456297 passed 83 relevant tests per OS; cross-build 51829456293 running. Add explicit legacy coordinator refusal and terminal rollback consistency/sync checks, three regression scenarios. Acceptance remains open pending full audit and exact-SHA CI.

C2 assertion audit checkpoint: baseline bootstrap 51829631569 passed 86 relevant tests per OS. Reviewed rollback (22), adapters (16), historical journal (7) source and coordinator interruption assertions. Matrix: deferred publication/ownership (4 new rollback tests): phase and preservation; coordinator (41): interruption, ownership, manifest and terminal checks; adapters (16): CLI bytes, input refusal, mock host ordering, SQLite schema and bytes; legacy (7): journal and target preservation. Strengthen generated coordinator interruption cases with terminal child phase and no staged payload assertions; add standalone post-unlink fsync retry regression. Host mocks are not live qualification; synthetic legacy shapes are not actual migration. Full per-case audit remains open. Cross-build and latest CI pending.

## C2 individual regression assertion inventory (not acceptance)
Implementation 7acea2f57369bb1a975ac0ebe4579af9d55f0528. Bootstrap 51829903325: jobs 160236065529 and 160236065924 passed 23 rollback, 41 coordinator, 16 adapter and 7 legacy cases each (69 new, 18 existing). Cross-build 51829903322 status at audit: build (ubuntu-24.04):in_progress/null, build (ubuntu-22.04):in_progress/null.

| Case | Direct assertion evidence (source inventory; multiline assertions abbreviated) |
|---|---|
| test_rollback_journal.test_deferred_commit | self.assertEqual(tx.read()["phase"], "published"); self.assertEqual(self.make().commit(), "committed"); self.assertEqual(self.make().commit(), "committed") |
| test_rollback_journal.test_deferred_rollback | self.assertTrue(self.make().rollback()); self.assertFalse((self.dest / "artifact.txt").exists()) |
| test_rollback_journal.test_destination_replacement_rejected | with self.assertRaises(MOD.RollbackError):; self.assertEqual((old / "artifact.txt").read_bytes(), b"payload") |
| test_rollback_journal.test_commit_before_publication_rejected | with self.assertRaises(Crash):; with self.assertRaises(MOD.RollbackError):; self.assertFalse((self.dest / "artifact.txt").exists()) |
| test_rollback_journal.test_commit_unlink_sync_retry | with self.assertRaisesRegex(OSError, "post-unlink"):; self.assertEqual(self.make().read()["phase"], "committed"); self.assertEqual(self.make().recover(), "committed"); self.assertEqual((self.dest / "artifact.txt").read_bytes(), b"payload"); self.assertEqual(list(self.state.glob("payload-*")), []) |
| test_transaction_coordinator.test_independent_child_commit_blocked | with self.assertRaisesRegex(mod.rb.RollbackError, "Parent"):; self.assertEqual(self.tx().recover(), "rolled-back") |
| test_transaction_coordinator.test_independent_child_rollback_blocked | with self.assertRaisesRegex(mod.rb.RollbackError, "Parent"): |
| test_transaction_coordinator.test_concurrent_recovery_blocked | with self.assertRaises(BlockingIOError): |
| test_transaction_coordinator.test_foreign_target_preserved | with self.assertRaises(mod.rb.RollbackError):; self.assertEqual(target.read_bytes(), b"foreign") |
| test_transaction_coordinator.test_preexisting_target_preserved | with self.assertRaises(mod.rb.RollbackError):; self.assertEqual(target.read_bytes(), b"foreign") |
| test_transaction_coordinator.test_rollback_interruption | with self.assertRaises(Crash):; self.assertEqual(self.tx().recover(), "rolled-back") |
| test_transaction_coordinator.test_rollback_intent_interruption | with self.assertRaises(Crash):; self.assertEqual(self.tx().recover(), "rolled-back") |
| test_transaction_coordinator.test_wrong_manifest_rejected | with self.assertRaises(mod.rb.RollbackError): |
| test_transaction_coordinator.test_empty_recovery | self.assertEqual(self.tx().recover(), "none") |
| test_transaction_coordinator.test_duplicate_names_rejected | with self.assertRaises(mod.rb.RollbackError): |
| test_transaction_coordinator.test_invalid_payload_rejected | with self.assertRaises(mod.rb.RollbackError): |
| test_transaction_coordinator.test_fsync_failure_before_commit | with self.assertRaises(OSError):; self.assertEqual(self.tx().recover(), "rolled-back") |
| test_transaction_coordinator.test_commit_recovery_fsync_failure | with self.assertRaises(Crash):; with self.assertRaises(OSError):; self.assertEqual(self.tx().recover(), "committed") |
| test_transaction_coordinator.test_legacy_journal_refused | with self.assertRaisesRegex(mod.rb.RollbackError, "Legacy journal"):; self.assertEqual((self.root / "destination/a").read_bytes(), b"A") |
| test_transaction_coordinator.test_child_guard_before_parent_journal | with self.assertRaisesRegex(mod.rb.RollbackError, "Parent"): |
| test_transaction_coordinator.test_corrupt_parent_journal | with self.assertRaises(ValueError): |
| test_transaction_coordinator.test_symlink_parent_journal | with self.assertRaises(OSError):; self.assertEqual(outside.read_text(), "keep") |
| test_transaction_coordinator.test_successful_multi_file_commit | self.assertEqual(self.tx().begin({"a": b"A", "b": b"B"}), "committed"); self.assertEqual(self.tx().recover(), "committed") |
| test_transaction_coordinator.test_reuse_rejected | with self.assertRaises(mod.rb.RollbackError): |
| test_transaction_coordinator.test_foreign_child_id_preserved | with self.assertRaisesRegex(mod.rb.RollbackError, "Foreign child"):; self.assertEqual((self.root / "destination/a").read_bytes(), b"A"); self.assertEqual((self.root / "destination/b").read_bytes(), b"B") |
| test_transaction_coordinator.test_other_thread_cannot_operate_child | with self.assertRaisesRegex(mod.rb.RollbackError, "Parent"):; self.assertFalse((self.root / "destination/a").exists()) |
| test_transaction_coordinator.test_legacy_parent_preserved | with self.assertRaisesRegex(mod.rb.RollbackError, "Legacy coordinator"):; self.assertEqual(p.read_bytes(), before); self.assertEqual((self.root / "destination/a").read_bytes(), b"A"); self.assertEqual((self.root / "destination/b").read_bytes(), b"B") |
| test_transaction_coordinator.test_terminal_rollback_sync_failure | self.assertEqual(self.tx().recover(), "rolled-back"); with self.assertRaises(OSError):; self.assertEqual(self.tx().recover(), "rolled-back"); self.assertEqual(list((self.root / "destination").iterdir()), []) |
| test_transaction_coordinator.test_terminal_rollback_foreign_target_preserved | self.assertEqual(self.tx().recover(), "rolled-back"); with self.assertRaisesRegex(mod.rb.RollbackError, "Unexpected target"):; self.assertEqual(p.read_bytes(), b"foreign") |
| test_transaction_adapters.test_cli_install_and_recover | self.assertEqual(self.cli("--bundle", str(self.bundle)).stdout.strip(), "committed"); self.assertEqual(self.cli("--recover").stdout.strip(), "committed"); self.assertEqual((self.root / "destination" / name).read_bytes(), |
| test_transaction_adapters.test_missing_bundle_member | with self.assertRaises(FileNotFoundError):; self.assert_unpublished() |
| test_transaction_adapters.test_oversized_bundle_member | with self.assertRaisesRegex(ValueError, "Oversized"):; self.assert_unpublished() |
| test_transaction_adapters.test_public_bundle_member | with self.assertRaisesRegex(ValueError, "Untrusted"):; self.assert_unpublished() |
| test_transaction_adapters.test_hardlinked_bundle_member | with self.assertRaisesRegex(ValueError, "Untrusted"):; self.assert_unpublished() |
| test_transaction_adapters.test_symlink_bundle_member | with self.assertRaises(OSError):; self.assert_unpublished() |
| test_transaction_adapters.test_nested_bundle_rejected | with self.assertRaisesRegex(ValueError, "separate"):; self.assert_unpublished() |
| test_transaction_adapters.test_host_resume_order | self.assertEqual(adapter.HostResumeAdapter(host).resume(), "verified"); self.assertEqual(host.mock_calls, [call.has_journal(), call.provision(resume=True), call.verify()]) |
| test_transaction_adapters.test_host_missing_journal | with self.assertRaises(ValueError):; host.provision.assert_not_called() |
| test_transaction_adapters.test_host_resume_failure_propagates | with self.assertRaises(OSError):; host.verify.assert_not_called() |
| test_transaction_adapters.test_database_missing_snapshot | with self.assertRaises(FileNotFoundError): |
| test_transaction_adapters.test_database_invalid_snapshot_preserved | with self.assertRaises(adapter.sqlite3.Error):; self.assertEqual(p.read_bytes(), b"invalid fixture") |
| test_transaction_adapters.test_database_valid_snapshot_read_only | self.assertEqual(adapter.DatabaseResumeAdapter(tmp, p.name).resume(), "verified"); self.assertEqual(p.read_bytes(), before) |
| test_transaction_adapters.test_qualification_order | self.assertEqual(adapter.qualify_recovery(self.root, host=resources.host, database=resources.database), "verified"); self.assertEqual(resources.mock_calls, [call.host.verify(), call.database.resume()]) |
| test_transaction_adapters.test_no_decision_no_resource_effect | self.assertEqual(adapter.qualify_recovery(self.root, host=resources.host, database=resources.database), "none"); self.assertEqual(resources.mock_calls, []) |
| test_transaction_adapters.test_failed_prerequisite_preserves_commit | with self.assertRaises(ValueError):; self.assertEqual(adapter.recover(self.root), "committed") |
| test_legacy_journal.test_planned | self.check_phase("planned") |
| test_legacy_journal.test_publishing | self.check_phase("publishing") |
| test_legacy_journal.test_published | self.check_phase("published") |
| test_legacy_journal.test_committing | self.check_phase("committing") |
| test_legacy_journal.test_committed | self.check_phase("committed") |
| test_legacy_journal.test_rolling_back | self.check_phase("rolling-back") |
| test_legacy_journal.test_rolled_back | self.check_phase("rolled-back") |
| coordinator 0:after_journal:planned | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 0:after_journal:publishing | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 0:after_stage | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 0:after_journal:published | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 0:after_publish | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 0:after_journal:committing | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 0:after_journal:committed | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 1:after_journal:planned | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 1:after_journal:publishing | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 1:after_stage | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 1:after_journal:published | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 1:after_publish | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 1:after_journal:committing | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator 1:after_journal:committed | Crash raised; two recoveries agree; child payloads absent; existing child phases terminal; target bytes or absence checked |
| coordinator global:applying | Same interruption assertions; expected rolled-back |
| coordinator global:commit | Same interruption assertions; expected committed |
| coordinator global:committed | Same interruption assertions; expected committed |

Audit limitations: generated scenarios share one assertion body; legacy helper checks all three operations reject and preserve journal/target bytes. Adapter host tests use mocks, database uses synthetic schema. Several refusal cases assert exception only, not complete workspace preservation. No physical power-loss or live-host rollback qualification. Inventory is not proof of exhaustive invariant coverage. Acceptance withheld pending cross-build and resolution of audit limitations.

Audit follow-up: strengthened five existing refusal cases (independent rollback, wrong manifest, invalid payload, child guard, reuse) with destination preservation or absence and journal absence where applicable. No production code change. Documentation bootstrap 51830392118 passed both OS; implementation cross-build 51829903322 Ubuntu24 passed genuine pinned SQLite round trip, Ubuntu22 pending. New test revision requires fresh gates; acceptance withheld.

## C2 scoped qualification — implementation gates passed
Qualified revision: b702947bfa1b8db35e16d61b7d143c0995cdae2d. Bootstrap 51830671158 jobs 160238533249 (22.04), 160238533569 (24.04) successful; logs show 23 rollback, 41 coordinator, 16 adapter, 7 legacy tests per OS (87 each, 69 new). Cross-build 51830671598 jobs 160238535119 (22.04), 160238534811 (24.04) successful; both logs confirm genuine pinned backend SQLite backup/restore round trip. Five strengthened refusal cases passed in coordinator suite. Main verified unchanged at b31cb744e6604596ecc48a353b5de3bd1ee18de6. Scoped acceptance: isolated cooperative file coordinator and resume qualification only; no live host rollback, production activation, automatic legacy migration, hostile same-UID guarantee, physical power-loss proof or exhaustive workspace preservation proof. Documentation-only acceptance commit bootstrap remains to be verified; no release or merge authorized.

## Batch D implementation checkpoint
Baseline 9ca5947dc7c1db7aacf4d2a8f83f4299fb19f7aa. Source-supported V1-04/06/07/08 corrections: retry parent and absent-journal sync, reject zero payload write, shared inode-checked journal temporary cleanup on caught failures, terminal rollback conflict detection. Five new deterministic regressions. Abrupt process death may leave untracked temporary files; no sweeping. Baseline reproductions not executed separately; CI pending. No Batch E or privileged activation.

Batch D follow-up: added parent journal fsync failure and replace failure tests, asserting foreign temp preservation, unchanged prior decision, target bytes and successful retry. Verified modes local-unit and rollback 100755, coordinator 100644. Initial CI 51870290744/51870290793 running at inspection. Baseline reproduction not run. Seven new tests total, acceptance pending exact-SHA CI.

## Batch D scoped acceptance
Qualified revision 6f764bc76a8b76d116939f00b1f94221fbf163ea. Bootstrap 51870377096 jobs 160365887469 and 160365887710 passed; 11 local-unit, 26 rollback, 43 coordinator tests each OS, including all seven new regressions. Cross-build 51870377041 jobs 160365887154 and 160365887490 passed genuine pinned SQLite round trip. Main unchanged at b31cb744e6604596ecc48a353b5de3bd1ee18de6. Scoped acceptance of tested retry synchronization, zero-progress rejection, caught temporary publication failures and standalone terminal conflicts. Baseline negative runs not executed; no physical power-loss proof. Cleanup failure can supersede original exception with chained context; abrupt death or failed cleanup can leave temporary files, preserved for inspection. Coordinator terminal stage conflict coverage not exhaustive. No Batch E, release or production activation. Documentation bootstrap pending.

## E1/E2 checkpoint
Resume-only decision engine with manifest binding, exclusive lock, durable progress and commit, 23 mock-adapter regressions. No privileged wiring yet. Existing lock mapping: provision /var/lib/.cptr-oneclick-provision.lock; local orchestrate.lock and shared state lock; direct entry serialization and bootstrap-before-state lock still unresolved. Global abort not implemented; no compensation of irreversible resources. CI pending. E3–E8 outstanding.

E3/E4 intermediate: added concrete command adapters for toolchain and host, and pinned database resume. Not wired into CLI: database verification currently mutates, bundle/unit boundaries overlap, and global direct-entry lock remains unresolved. Do not activate these adapters until separate read-only verification and lock contracts are implemented. No acceptance claimed.

E2 intermediate: global lock primitive at /var/lib/.cptr-installer.lock, validates inherited descriptor and passes it to subprocesses; five tests added. Not yet wired into direct entry points. Previous bootstrap 51871636003 passed both OS; cross-build pending. No acceptance.

E2 integration: seven privileged shell entry points now re-exec under global lock with PID guard and inherited descriptor validation; adapter command passes inherited fd. Existing resource locks unchanged. Python direct entry and install-toolchain/qualification paths still require audit. Unified CLI and read-only resource verification not yet exposed. CI pending.

E2 remediation: exact-SHA bootstrap 51871836699 failed both OS because isolated bootstrap fixture omitted new lock dependency. Copy actual helper, retain assertions. Extend global guard to standalone toolchain and qualification shell entries. Retest pending; direct Python paths and unified CLI remain open.

E5 intermediate: split bundle preparation and validation from unit publication, preserving default local installer behavior. Database and unit verify now explicitly refuse rather than mutate. Bundle verification uses temporary token fixture and existing validator; not strictly side-effect free. Unified CLI remains disabled. Baseline bootstrap one job passed, other running; cross-build pending. No acceptance.

E5 verification: extracted installed-file comparison, explicit --verify rejects pending journals without recovery or daemon reload; two preservation regressions. CLI still creates/acquires resource lock. Pinned backend bootstrap inspected: init_db mutates; identity requires auths username cptr-oneclick, user role user, matching SHA256 key named oneclick-readonly and four exact read scopes. Key model path attempted returned 404; schema inspection and DB verifier outstanding. Baseline bootstrap passed, cross-build pending.

E4: pinned backend migration 0016 and db.py inspected. Added offline identity verifier and six synthetic preservation regressions. Immutable SQLite requires proven quiescence; refuses sidecars, not wired into privileged adapter until quiescence and real pinned backend integration are qualified. No acceptance. Baseline CI running.

E4 real backend qualification: added offline verifier integration against pinned backend in disposable data directory, checking file bytes before/after; workflow copies actual verifier alongside fixture. Baseline bootstrap 51872255651 passed both jobs; cross-build pending. Live adapter remains disabled until quiescence contract is established. New test pending CI.

E2: direct host and local-unit Python CLI now acquire or validate global lock before resource locks; host journal probe passes inherited fd. Exact baseline refs verified; workflow query returned no runs at inspection. No new test execution or acceptance. Database and unified CLI remain outstanding.

E4: cross-build 51872436069 failed both OS on legitimate backend WAL sidecars. Verifier now uses private temporary DB+WAL copy, source metadata checks and integrity check; rejects rollback journal and malformed WAL header. Offline caller contract still required; no live adapter or CLI enabled. Retest pending.

E4: bootstrap 51873933798 passed both OS; cross-build 51873933812 running. Database adapter now invokes explicit initialize-host --verify, retaining global/resource locks and host checks, refusing service-account processes before and after isolated verification. Process checks are not an atomic exclusion of external launches; unified CLI remains unwired pending qualification. No activation.

E6: development-only Python CLI fresh/resume/status/verify for already provisioned host and staged release, global lock, pinned build marker tuple bound to coordinator journal; old four-field core manifests remain compatible. Toolchain verification no longer calls recovery. Not a bare-host installer, no full artifact digest, no production activation. Baseline workflows 51874043520/51874043472 running; new CLI not yet qualified.

E7: baseline bootstrap 51874116712 passed both jobs; cross-build 51874116755 running. Added disposable CI unified CLI status/fresh/resume/verify, duplicate fresh and digest mismatch refusal, plus two core tuple regressions. Runner Node fixture provenance is not real acquisition qualification. New gates pending; full artifact binding and atomic quiescence outstanding.

E7: bind staged release content digest to journal, excluding generated bundle verified separately. Symlink text is bound, not external target bytes; no signed provenance claim. Added artifact mismatch preservation regression. Baseline CI 51874240413/51874240429 still running. Atomic database quiescence and real process interruption qualification outstanding.


## Batch E remediation — private source, SQLite lock and artifact boundaries
Baseline df9c1d557cb5b549f4a88014ed46a12c1c3358d7 (tree 00d7bf3bfb2e978f01ac043cfdd3239b66f5d700). Exact push bootstrap 51874346186 successful; cross-build 51874346121 failed on both jobs 160378710389 (24.04) and 160378710610 (22.04). Both logs showed six real pinned backend bootstrap tests OK, genuine SQLite backup/restore round trip, then E6 CLI fresh failed with permission error opening verifier under mode-0700 root staging directory. Fix: root opens trusted verifier source, feeds it to isolated service-account interpreter on stdin; CI deliberately retains private source. No production activation.
Artifact binding rejects external/dangling symlinks, links into excluded generated bundle/lock, external hardlinks, and traversal errors; UV copy mode avoids cache hardlinks. Validated empty root-owned preparation lock is excluded alongside separately validated bundle because normal successful preparation creates it. Database verification holds a nonblocking exclusive SQLite Unix-VFS byte-range lock on source db while copying DB+WAL and verifying private copy; checks source fingerprint again after query, validates exact scopes list, rejects rollback journal. Host init/verify require inactive service states and absence of CPTR account processes before/after. Advisory lock protects conventional separate-process SQLite access, not hostile root, same-process connections, noncooperating VFS, or arbitrary raw writes; bootstrap mutation uses pinned backend's own SQLite transaction and service checks. Staged artifact trust is root-controlled, not signed provenance; abrupt interruption inside bundle preparation may leave a temp directory requiring explicit inspection. No physical power-loss proof.
Local partial checkout from exact tree on Debian 13, Python 3.12.16, unprivileged: new tests against baseline yielded 6 artifact failures and 3 SQLite failure scenarios (DELETE/WAL contention and scope mapping). Corrected three test modules: 51 unittest tests OK, including 18 SIGKILL boundary subtests with file-backed fixture adapters, cross-process contention/lock release, committed crash WAL authority, and preservation checks. Existing database test connections explicitly closed. Shell syntax and extracted CI script syntax pass. Full project runner not executed locally (partial checkout; no sudo, no Ubuntu/systemd host); actual disposable-host integration is delegated to unchanged Ubuntu matrix via committed CI, now with private-source, global contention, artifact mismatch and non-systemd CPTR-process rejection assertions. Exact new-SHA CI pending; all ten acceptance gates remain subject to qualification. No merge, production deployment or model setting change. Main verified b31cb744e6604596ecc48a353b5de3bd1ee18de6.
Changed-file SHA256 fingerprint before commit (local exact contents):
\n```
24734701ed2cb3158aa7d380707d81db4804ac78deed09f8977cdcc84063365c  .github/workflows/full-build.yml
7b05a686dba7926ee546e01559835fd11af8b9f7ea09eb8408c6e0723e8fb09b  oneclick/build-release.sh
f924db0e5dd88352893cc54057f964fcb22d057841663cc4e56fccc17c2aff84  oneclick/initialize-host.sh
db647828a035fd5d811d10af5859889409606997713164f2d5ab6f15c98b04a8  oneclick/installer-resource-adapters.py
cdce787d9aceed57b322da442f7edf55d7a36477a6d1e7ebb6b5ebb35d2ba079  oneclick/verify-database-identity.py
474165ecb2952255d9809267a960290bb312e67e2a849afced1b890b1df49b61  tests/test_installer_coordinator.py
fbf47001de5e79ebca5ca57f5005aad91556c0da280827126643032bbd0ba74a  tests/test_database_identity.py
3d879fbf9874dafc63f37cf3b9057050ac799e48a915d406e778fc22d2239359  tests/test_global_installer_lock.py
Python 3.12.16
GNU bash, version 5.2.37(1)-release (x86_64-pc-linux-gnu)
```


### Batch E direct toolchain serialization follow-up
Parent a0a6fe03143496570b924fdda135510bb1fcc529 (tree f378d61ab8345fa1c20ca34c75653ce07bc1b914). Full local materialization: 84 remote blobs independently hash-verified, modes preserved, git write-tree exactly matched remote tree. Ran full bash tests/development-checks.sh against exact tree using a synthetic local commit (Debian13/Python3.12.16): exit 0, 18 unittest suites/231 tests plus shell checks. Exact parent bootstrap run 51876324960 passed both Ubuntu jobs (160385011888, 160385012198); logs include 35 installer-coordinator, 6 global-lock, 10 database tests, genuine Node/UV acquisition, publication, provenance and recovery. Parent cross-build 51876324940 still running at inspection. Direct privileged toolchain provenance CLI previously lacked global locking and dropped inherited global fd at subprocess boundary. Acquire/validate global lock before toolchain lock, propagate both descriptors, serialize staging cleanup CLI; contention returns 75 for provenance. Added actual dual-descriptor subprocess regression with current-UID isolated lock fixtures; extended disposable CI global contention to direct verify/recover. Full local runner rerun on modified tree, 18 unittest suites/232 tests plus shell checks, exit 0. Exact new-SHA CI and disposable-host qualification pending. No acceptance certification; no model settings, main or production change.

### Batch E real privileged process-death qualification
Parent d92f34a3c2b7ff550b6a3050d8c8f055d8167011, tree b99b70a63799cb7423953fa0ebad6196eb7eeea5. Exact parent bootstrap 51876641576 both Ubuntu jobs 160386019534 and 160386019771 successful; parent cross-build 51876641572 and earlier 51876324940 in progress at observation. Added disposable workflow-only harness: 24.04 real privileged fresh CLI uses actual adapters and a test-only coordinator fault callback, synchronizes via inherited pipe at durable recorded:database, parent SIGKILLs installer process, checks applying status/verify refusal and unchanged journal, resumes through public CLI then verifies matching token inode and digest without logging credentials. 22.04 retains direct successful fresh path; both still run resume/status/verify, mismatch and global contention checks. No production fault hook or journal contract change. Added three local regressions: source lock excludes new SQLite writer during copy, link spelling bound, transitive link into excluded lock rejected. Local full offline runner exit 0: 235 tests across 18 unittest suites plus shell checks (54 installer/global/database test methods including 18 SIGKILL subcases and both rollback/WAL contention modes, 72 total scenarios when expanding these subcases). Host harness compiled and CI shell body syntax checked; actual privileged SIGKILL path not run locally (unprivileged Debian host). New exact-SHA CI pending. No acceptance certification.

### Batch E WAL corruption fail-closed follow-up
Parent c06dbedd62a0573895b0eb03d4f1259b87dfef54 tree 2206c75aafa73a98e31ffcc8618898ab08ec99e7. Exact parent bootstrap 51876979675 passed both Ubuntu jobs 160387098399 and 160387098620 (log evidence: 37 installer, 6 lock, 11 DB tests, genuine Node/UV qualification). Exact earlier a0a6fe03143496570b924fdda135510bb1fcc529 full-build 51876324940 passed both jobs 160385012127/160385012447; logs confirm genuine backend 6 tests, SQLite backup/restore, normal unified CLI fresh/resume/status/verify, provenance rejection and authenticated local qualification. Later cross-build 51876641572 and 51876979619 remain in progress. Reproduced a critical remaining safety defect against parent source: corrupting checksum bytes of a committed WAL header made SQLite ignore the WAL and verifier ACCEPT stale main-file identity. Fix validates SQLite WAL version/page-size/header checksum, full current-generation frame checksum and salts on private copy; refuses incomplete or ambiguous all-stale tails, allows valid prior-generation stale frames after current frames, and opens source WAL once with O_NOFOLLOW and inode match. No source modifications. Four additional tests cover corrupt header/frame/first-frame salt and genuine WAL restart with stale generation tail. Corrected test fixture's initial no-op update to a real page write to force WAL reset; no expectation weakened. Local full offline runner 239 tests across 18 suites plus shell checks, exit 0. Actual pinned backend and privileged recovery require exact new-SHA CI; no certification. SQLite native checksum is not cryptographic authentication, and ambiguous/materially damaged WAL is refused rather than automatically repaired. Main remains outside scope; no production activation.

### Batch E public development-only dispatch
Parent ec6a49cfa35df323c7c7571bfd24f911244db211 tree 8d4ee420f77352b2d22aa21a6a6427b7df54eaca. Parent exact bootstrap 51877502127 successful both Ubuntu jobs 160388827211 and 160388827485; cross-build 51877502150 running. Earlier direct-lock revision d92f34a3c2b7ff550b6a3050d8c8f055d8167011 full-build 51876641572 both Ubuntu jobs successful; actual process-death revision cross-build 51876979619 running. The coordinator CLI previously required directly invoking its internal Python module. Added explicit install.sh --development-installer fresh|resume|status|verify RELEASE NODE_VERSION NODE_SHA256 UV_SHA256 route with exact argument count, mode refusal and isolated system Python. Existing dispatch/default refusal unchanged. Added six shell dispatch cases (four success-path fixture exits, invalid mode and missing args). Disposable CI stages root-owned install.sh and invokes public CLI for normal and recovery status/resume/verify/negative flows; 24.04 fault harness still instruments actual internal fresh coordinator then invokes public CLI to recover. README describes development-only scope, offline verification and non-production restrictions. Shell dispatch/syntax, Python compilation, workflow YAML/extracted shell syntax and full local offline runner (239 tests across 18 unittest suites plus shell checks) pass. Exact new-SHA bootstrap/cross-build and real host SIGKILL qualification still required. No acceptance certification.

## Batch E scoped implementation qualification — 2026-12-26
Qualified implementation revision **2654232bcfb98a360d1438990c2903a3f24f3b99**, tree 534f820e7c1a5e8c81ba68cad27bd1f8d8b20922, branch feat/oneclick-v1. Verified main b31cb744e6604596ecc48a353b5de3bd1ee18de6 unchanged. Five fast-forward implementation commits from df9c1d557cb5b549f4a88014ed46a12c1c3358d7; 16 changed files, +754/-67. Exact current implementation tree materialized locally; remote blob/mode/tree checks matched. Local clean tracked synthetic checkout, Debian 13/Python 3.12.16, bash tests/development-checks.sh exit 0 (239 unittest tests across 18 suites plus shell checks). Generated pycache excluded from tracked fingerprint.
- Exact push bootstrap 51877743242, both jobs 160389636709 (22.04), 160389636978 (24.04) SUCCESS. Logs inspected: 239 tests each, including 37 coordinator + 6 global-lock + 15 DB test methods; expanding the 18 SIGKILL boundaries and two journal-mode contention cases yields 76 installer/global/database scenarios. Shell dispatcher tests and genuine Node/UV acquisition/publication/provenance/recovery passed on each.
- Exact push cross-build 51877743142, both jobs 160389636529 (22.04), 160389636844 (24.04) SUCCESS. Both logs inspected: genuine pinned backend six bootstrap integration tests, SQLite backup/restore round trip, public unified CLI committed/resume/verify, altered release and digest mismatch rejection, local authenticated MCP discovery and qualification. 22.04 exercised normal fresh; 24.04 explicitly logged real privileged installer SIGKILL after recorded database checkpoint, resume and identity preservation. Both confirmed no boot enablement or tunnel activation. Separate CPTR-account process and global contention negative assertions ran in the successful workflow body. Runner-provided Node fixture in full-build remains distinct from real toolchain acquisition proved in bootstrap.
- E1–E8 scoped evidence: durable manifest/journal decision and resume, independent process global serialization, toolchain/host/database/bundle/unit adapters, pinned release tuple plus content binding including external link refusals, native SQLite lock and private WAL validation, public development-only dispatcher, meaningful failure-injection and real disposable-host recovery, exact-SHA CI and checkpoint. All known executable checks of this scope pass; the historical ten-gate checklist was referenced but not enumerated in recovered approval context, so no unsubstantiated original 10/10 certification. Do not advance to Batch F, merge or deploy based on this evidence. No physical power-loss proof, hostile root/noncooperating SQLite VFS exclusion, signed release provenance, arbitrary host rollback, credential rotation, live database replacement or production activation; ambiguous WAL fails closed. Ubuntu 24.04 real process-death qualification does not independently prove same interruption on 22.04 (normal fresh tested there). This evidence-only checkpoint changes no implementation; qualified revision above remains the exact cross-build evidence.

Batch F: Replit reported missing /usr/bin/python3; adapt only isolated dispatch fixture when absent, retain actual privileged entry unchanged. Vite CVE-2026-140097 confirmed; candidate 8.2.6 subject to registry and lock resolution. Upstream dependency changes and full qualification pending. Tests not yet run for this change.


## Batch F qualification checkpoint (2026-12-26)
- MCP read-only qualification: 809a7498982655ee450ae2fe907b3f4afef2714e, run 51882652498 passed. Extension: 8398b423cb51c31a19f0fe0de9c81de2fb25cefd, run 51882791905 passed.
- Backend f45cd3e0ac58335c510837135b02d2d8b6cc30cd, run 51883431627: npm ci and high-severity audit passed; frontend 0 errors/267 warnings; separate service-worker typecheck failed with two manifest path errors.
- Backend 8500027ed7bf9a9b2db04e2fa16da20551384cff normalizes manifest paths and adds precache regression; run 51883704696 in progress at observation. Not qualified.
- Pending: production build, committed backend lockfiles, security regressions, frozen Python packaging, authenticated MCP and browser journeys. Keep release pins unchanged until mandatory gates pass. No production deployment or paid Replit execution.

### Batch F frozen dependency and independent security evidence
- Backend 56a10dd1ffcd5386ca679011af2400eb34aedc38, exact push 51886995897: committed package manifest and lockfile installed with npm ci; audit reported zero vulnerabilities; Svelte check zero errors and 173 warnings. Production build gate failed: Mermaid ELK chunk 1468 KiB exceeds 900 KiB. No route budget violations reported; exact closure sizes not recorded. Independent checksum recomputation pending.
- Backend 8d1686d21196457a2dc34e72e104e8794ac6f899, exact push 51887292425, job 160420327613 succeeded: frozen Python dependencies (no project installation) and four existing security suites, 19 tests passed in 6.99 seconds. Frontend job 160420327858 still running at observation. This is not full wheel packaging or authenticated integration qualification.
- Outstanding: ELK remediation without feature removal, remaining compiler warnings, additional security regressions, full frozen packaging, authenticated MCP/browser integration, exact-SHA acceptance. Release pins unchanged; no certification, merge or deployment.
