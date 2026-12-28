# Local development qualification

This document describes the non-production engineering acceptance process. `RELEASE_QUALIFIED=false` is mandatory until every applicable real-host and release gate has been independently demonstrated. Fixture success is not authorization to publish releases or activate unrelated services.

## Development installer

The public `install.sh --development fresh|resume|status|verify RELEASE NODE_VERSION NODE_SHA256 UV_SHA256` path uses immutable source/toolchain binding, a privileged controller, unprivileged build, trusted sealing, and a durable installer transaction. The installation and local qualification stages are separate. Existing incomplete transactions must be resumed against their original bound identity. Do not remove or forge release/journal/receipt files to make an interrupted transaction appear complete. A legacy receipt without sufficient process identity must fail closed until terminal evidence establishes safe recovery.

Persistent local ports are assigned before bundle sealing; the root-controlled single-link `ports.json` is reused rather than renumbered. The operator command `cptrctl doctor` probes its verified backend and MCP ports. Run it from a trusted installer checkout with appropriate root read access to that protected journal. `cptrctl doctor --legacy-defaults` explicitly probes the historical 8000/8787 pair and is not evidence of the currently installed assignment. Health probes alone do not establish authentication, sandbox, OAuth, or tunnel authorization.

## Regression campaigns

Run the ordinary non-root suite from the repository root:

```sh
bash tests/development-checks.sh
python3 tests/test_terminal_recovery.py
bash tests/development-orchestrator-acceptance.sh
```

The following privileged fixture tests are confined to new private namespaces and fixture-generated credentials. They do not attest the real host's production trust anchor or live service state. Inspect the fixture scripts before running on a host containing user data.

```sh
sudo -n env PYTHONDONTWRITEBYTECODE=1 python3 tests/test_terminal_recovery.py
sudo -n bash tests/private-mount-prebuilt-acceptance.sh
sudo -n unshare --mount --propagation private env PYTHONDONTWRITEBYTECODE=1 python3 tests/private-mount-cross-device.py
sudo -n unshare --net env PYTHONDONTWRITEBYTECODE=1 python3 tests/private-net-port-journal.py "$PWD/oneclick/host-ports.py"
sudo -n unshare --net --mount --propagation private env PYTHONDONTWRITEBYTECODE=1 python3 tests/private-net-mount-doctor.py "$PWD/cptrctl"
```

Test the exact proposed source tuple, including clean package installs under supported toolchain versions. The ELK engine must preserve all approved functional parity checks and the 1,638,400-byte aggregate and 1,433,600-byte individual absolute gates. Don't bypass engine checks or use previously generated unverified assets to claim a clean build.

## Real-host qualification gates

Before calling an installation complete, record the actual systemd unit state, persistent port identity, installed SQLite/migration identity, frontend readiness, authorized authenticated MCP, and separate browser/tunnel/plugin acceptance. A rootless gVisor sandbox probe must be tested under the host's actual security policy. Never disable AppArmor or relax global confinement to turn a failing probe green. Preserve the original user's services and credentials throughout.

Measure fresh installation, cached installation, upgrade, recovery, rollback and verification as real lifecycle operations with the specified limits (180, 60, 45, 30, 10 and 5 seconds respectively). The existing immutable single-release transaction is not itself a verified upgrade operation. Isolated transactions using simulated systemd or mock component builds cannot substitute for real-host timings. Keep each exact source hash, command exit receipt, log hash and unresolved qualification limitation distinct; treat wrapper-level execution status discrepancies as separate evidence.
