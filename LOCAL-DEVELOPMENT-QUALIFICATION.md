# Local development qualification

This document describes the non-production engineering acceptance process. `RELEASE_QUALIFIED=false` is mandatory until every applicable real-host and release gate has been independently demonstrated. Fixture success is not authorization to publish releases or activate unrelated services.

## Development installer

The public `install.sh --development fresh|resume|status|verify RELEASE NODE_VERSION NODE_SHA256 UV_SHA256` path uses immutable source/toolchain binding, a privileged controller, unprivileged build, trusted sealing, and a durable installer transaction. The installation and local qualification stages are separate. Existing incomplete transactions must be resumed against their original bound identity. Do not remove or forge release/journal/receipt files to make an interrupted transaction appear complete. A legacy receipt without sufficient process identity must fail closed until terminal evidence establishes safe recovery.

Persistent local ports are assigned before bundle sealing; the root-controlled single-link `ports.json` is reused rather than renumbered. The operator command `cptrctl doctor` probes its verified backend and MCP ports. Run it from a trusted installer checkout with appropriate root read access to that protected journal. `cptrctl doctor --legacy-defaults` explicitly probes the historical 8000/8787 pair and is not evidence of the currently installed assignment. Health probes alone do not establish authentication, sandbox, OAuth, or tunnel authorization.

## Authorized retirement of a legacy uninstalled attempt

The normal dispatcher deliberately refuses a legacy running receipt without
complete process identity. If an operator has recorded the exact old boot ID,
original root journal SHA-256, and original receipt SHA-256 before an authorized
reboot, the separate root-only `retire-legacy-development.py` entry can retire
that never-installed attempt. It checks the current boot differs, original file
metadata predates the current boot, exact identities/hashes and absence of any
installed transaction or CPTR units. The operation archives the original tree,
receipt and journal without replacing or rewriting their contents, and restores
the delegated empty releases parent to root. The durable retirement intent
makes a same-boot interrupted archival replay safe. It is not an uninstall,
an upgrade command, or a substitute for proof of a genuine reboot.

If a new local proposal needs a different digest-pinned Node/UV tree, the
separately staged toolchain path is restricted to the two digest prefixes.
`rotate-development-toolchain.py` independently verifies both complete
provenance trees and atomically exchanges them only on a never-installed
host with no active pipeline or CPTR service and no current toolchain user.
The complete older tree is retained under an explicit archive name. The
normal dispatcher does not change the toolchain identity of an existing
pipeline. Neither maintenance entry creates production release authority.

## Optional offline source acquisition for local development

A separate root-controlled installer source snapshot may opt into local Git
bundles instead of fetching the fixed public GitHub sources. This is not a
production signing mechanism and must not change the historical release
manifest or existing transaction binding. In that separate snapshot:

- Use explicit `LOCAL_SOURCE_BUNDLES=true` and `RELEASE_QUALIFIED=false`.
- Bind each `BACKEND_SHA`, `PLUGIN_SHA`, and `EXTENSION_SHA` to an exact Git
  commit and its corresponding `*_BUNDLE_SHA256` to the exact bundle bytes.
- Place `backend.bundle`, `plugin.bundle`, and `extension.bundle` in
  `local-source-bundles/` beside the manifest. The complete manifest and
  source directory must be root-controlled, non-writable by the build user,
  and accessible for read-only acquisition. Each bundle must be a private,
  immutable regular file with one hard link.
- The worker verifies the opened bundle's SHA-256 and advertised HEAD,
  fetches the verified file descriptor, and checks the exact detached
  commit. It does not fall back to the Internet on validation failure.
  The pipeline journal binds the three bundle digests as well as commits.

This mode allows an unpublished local proposal to be evaluated without
publishing or pushing any repositories. Dependency acquisition and
qualification remain separate from Git source acquisition. The offline-fixture
entry deliberately stops after acquiring source; it does not claim a full
offline dependency build, release seal, or host installation.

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

## Optional private OpenAI Secure MCP Tunnel (not public distribution)

After local installation and authenticated MCP qualification, stage the pinned OpenAI tunnel-client archive with:

```bash
bash oneclick/acquire-tunnel.sh /path/to/new-tunnel-client.zip
sudo bash install.sh --openai-tunnel prepare /opt/cptr/releases/RELEASE /path/to/new-tunnel-client.zip
sudo /opt/cptr/tunnel-runtime/manage status
```

The managed unit is separate from the immutable release, initially inactive and disabled, and uses a persistent conflict-aware loopback health port. It follows the simple-mcp outbound-only runtime model, retains CPTR's bearer authentication for both regular requests and discovery, disables only the OAuth metadata discovery mechanism (not authentication), and does not reuse an existing simple-mcp tunnel identity. No inbound listener is opened.

Create a **distinct** tunnel in [OpenAI Platform tunnel settings](https://platform.openai.com/settings/organization/tunnels) and a restricted runtime API key with Tunnels Read + Use. Enter them locally using the hidden prompt, never on the command line or in chat:

```bash
sudo /opt/cptr/tunnel-runtime/manage configure
```

Credentials are stored in a root-only directory, delivered to the cptr service using systemd LoadCredential, and never added to the sealed release. The new service is enabled at boot only once its own listener reports ready. Its dependencies start the newly installed MCP/backend when needed. A failed new-tunnel activation stops only the new tunnel, not the protected simple-mcp services. `manage activate` retries the configured identity; `manage status` reports readiness without credentials. OpenAI-side connector creation, authenticated remote discovery and public plugin submission are separate gates; Secure MCP Tunnel alone is private and does not satisfy public plugin distribution.

### Private connector compatibility runtime

The plugin must describe the actual transport authentication. The private OpenAI tunnel requires its strong loopback bearer and must not advertise a separate ChatGPT OAuth grant; public/OAuth deployments retain OAuth tool metadata. Never disable HTTP authentication or edit a sealed release in place to change tool metadata.

A verified plugin-only build can be staged as a release-bound, content-hashed private connector runtime and switched independently from the original local MCP unit:

```bash
python3 -I oneclick/tunnel-connector-runtime.py fingerprint /path/to/verified/plugin/dist
sudo bash install.sh --private-tunnel-connector prepare /opt/cptr/releases/RELEASE /path/to/verified/plugin/dist PLUGIN_COMMIT DIST_DIGEST
sudo bash install.sh --private-tunnel-connector switch /opt/cptr/releases/RELEASE
sudo bash install.sh --private-tunnel-connector status /opt/cptr/releases/RELEASE
```

The managed connector uses a distinct persistent loopback port, sealed original dependencies, private root-controlled environment, and a separate service required by the tunnel on boot. Switch only after modern/legacy authenticated discovery, no-extra-OAuth metadata, unauthenticated rejection, and actual read-only backend call pass. Only the new tunnel restarts, with rollback on readiness failure; original CPTR backend/MCP and independent simple-mcp tunnel stay intact. ChatGPT-side setup still requires an actual successful connector discovery attempt.

A private outbound tunnel by itself has no ChatGPT-browser-reachable HTTPS origin for Live Workbench. The private profile therefore remains tool-only, without publishing a widget resource or relaxing the HTTPS/CSP checks. Public/OAuth profile resources and metadata retain their existing behaviour. A subsequent verified connector-only build may be applied with:

```bash
sudo bash install.sh --private-tunnel-connector upgrade /opt/cptr/releases/RELEASE /path/to/verified/plugin/dist PLUGIN_COMMIT DIST_DIGEST
```

The upgrade preserves a root-controlled old/new profile intent, both immutable connector runtimes, and the original sealed release. It reuses the same private listener and bearer, atomically changes the dedicated connector unit/profile, restarts only the dedicated connector, verifies authenticated tool-only discovery and tunnel readiness, and replays the previous profile if the readiness check fails.

### Separately authorized ASUS system-check access

The bootstrap identity and its four read-only scopes remain unchanged. Only after the operator explicitly authorizes task creation and local command execution, a dedicated API-only principal and workspace may be provisioned for the private connector:

```bash
sudo bash install.sh --asus-system-check-access /opt/cptr/releases/RELEASE
```

The connector receives only workspace:read, task:read, coding:read, git:read, task:write and command:execute. It does not receive coding:write, autonomous:run, command:external, root or delegation authority. The separate key is stored root-only; it is not written to the sealed bundle or displayed. The original backend credential remains valid and read-only. The dedicated workspace and principal are separate from the original owner identity. The command is idempotent and verifies the actual connector's workspace rather than accepting an unverified credential switch.
