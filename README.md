# CPTR ChatGPT Plugin — complete fresh-VM setup and recovery guide

> **Private operator runbook.** Last inspected: **2026-10-08** (GCloud CPTR host). This repository contains setup procedures and redacted configuration examples only, **not** keys, passwords, database dumps, Cloudflare tokens, OAuth client secrets, device credentials, certificates, or live session artifacts.
>
> **Status:** Repository and source inspection complete; the procedures below are **not** a claim that a fresh-VM restore has been executed. Revalidate all versions, paths, domains, settings, and branch heads before operating on a new VM.

## 0. Use this on a new VM

For a concise copy/paste instruction to ChatGPT/CPTR, see [FRESH_VM_PROMPT.md](FRESH_VM_PROMPT.md). For a checklist usable as deployment evidence, see [VERIFICATION.md](VERIFICATION.md).

**Preferred procedure:** provision an isolated **canary VM and hostname**, validate everything (including actual browser/MCP OAuth in ChatGPT), then request separate authorization before repointing any production domain or replacing an existing service. This guide does not authorize deployments or credential rotation.

1. Choose topology (single GCloud VM, or split plugin and backend hosts), public hostname, and exact immutable repository revisions.
2. Prepare host, service user, Python + uv, Node.js, Git, Caddy, and optionally cloudflared/FDX/Chrome.
3. Clone and build the three repositories in one sibling directory; run source/contract tests.
4. Provision the CPTR backend, create a **scoped** API credential using its admin UI, and prove backend readiness.
5. Configure the Node MCP adapter, durable Live Workbench state, and the selected OAuth edge mode.
6. Create DNS/TLS/Cloudflare Access configuration with **Cloudflare Managed OAuth** or explicitly qualified native OAuth; do not mix modes.
7. Attach Chrome only if paired-user browser control is required. Pair each device through a fresh authenticated challenge.
8. Run public-edge, authenticated MCP contract, and ChatGPT device smoke tests; pin the verified SHA tuple.
9. Back up persistent application data and encryption secrets outside Git; record rollback SHA and restore procedure.

### Development-only transactional installer (feature branch)

This command is for an already provisioned, disposable development host and a staged, root-owned release under `/opt/cptr/releases/NAME`. Use a trusted, root-controlled installer checkout and independently approved Node/UV archive SHA256 values. It does not provision an arbitrary existing server, enable boot services, start a tunnel, or authorize production deployment.

```bash
sudo bash install.sh --development-installer status "$RELEASE" "$NODE_VERSION" "$NODE_SHA256" "$UV_SHA256"
sudo bash install.sh --development-installer fresh "$RELEASE" "$NODE_VERSION" "$NODE_SHA256" "$UV_SHA256"
# After interruption, explicitly resume using the original release and digests:
sudo bash install.sh --development-installer resume "$RELEASE" "$NODE_VERSION" "$NODE_SHA256" "$UV_SHA256"
sudo bash install.sh --development-installer verify "$RELEASE" "$NODE_VERSION" "$NODE_SHA256" "$UV_SHA256"
```

`fresh` rejects an existing decision; `resume` continues the recorded transaction without rotating the bootstrap credential; `status` reports the journal phase; `verify` requires a committed decision, matching pinned release tuple/content, and offline database identity. All commands serialize through the global installer lock; status and verification may create lock files but must not perform resource installation. Stop development services before invoking database verification; an active CPTR account process or uncertain/damaged SQLite WAL is refused. Do not delete or edit journals to force recovery. Local service qualification is a separate, opt-in operation; it only starts the namespaced CPTR services, never unrelated services, and production remains separately gated.

For a coherent development-only workflow on a compatible Ubuntu host, bootstrap/provision only CPTR-owned resources, then use the explicit orchestration stages. `build` must run as an unprivileged build account (it supervises `build-release.sh` and checks the completed marker, supervision receipt and required artifacts); `seal` runs as root and refuses unbuilt, mismatched, non-root-owned or writable releases before sealing. `install` re-verifies the sealed release content before invoking the root installer transaction, and `qualify` is an explicit journaled local backend/MCP stage with separate `verify`:

```bash
# Unprivileged build account; the releases directory must be delegated for this build.
bash install.sh --development-orchestrate build /opt/cptr/releases/NAME oneclick/releases.env
# Root: seal release (never runs an unbuilt release) and install inactive resources.
sudo bash install.sh --development-orchestrate seal /opt/cptr/releases/NAME
sudo bash install.sh --development-orchestrate install fresh /opt/cptr/releases/NAME "$NODE_VERSION" "$NODE_SHA256" "$UV_SHA256"
# Explicit local qualification stage and separate read-only verification.
sudo bash install.sh --development-orchestrate qualify fresh /opt/cptr/releases/NAME "$NODE_VERSION" "$NODE_SHA256" "$UV_SHA256"
sudo bash install.sh --development-orchestrate qualify verify /opt/cptr/releases/NAME "$NODE_VERSION" "$NODE_SHA256" "$UV_SHA256"
sudo bash install.sh --development-orchestrate report /opt/cptr/releases/NAME "$NODE_VERSION" "$NODE_SHA256" "$UV_SHA256"
```

The public `--development fresh|resume|status|verify RELEASE NODE_VERSION NODE_SHA256 UV_SHA256`
entry now dispatches to `oneclick/development-dispatcher.py`. **Fresh supports
an existing Ubuntu 22.04/24.04 host without disposable-machine acknowledgement**,
invoked through `sudo` by a non-root builder with the root-owned installer
source and reviewed pinned digests. It preserves unrelated services and databases,
refuses foreign CPTR paths, and installs only missing prerequisite packages
without upgrading existing packages. It runs the development bootstrap
under the inherited global lock, delegates only the new release directory to
the invoking build account, runs supervised build as that unprivileged account,
privileged seal (restoring root ownership), then the transactional inactive
installer. It writes a root-only, durable stage journal at
`/var/lib/.cptr-development-pipeline.json` with immutable release/toolchain
binding. The local installation does not activate services until separate
qualification, and neither the tunnel nor ChatGPT OAuth is enabled automatically.
CPTR loopback backend/MCP ports are selected around existing listeners, persisted
under `/var/lib/cptr-oneclick/ports.json` and bound to the sealed service bundle.
Example on an existing Ubuntu host after verifying the root-owned staged source:

```bash
sudo bash install.sh --development fresh "$RELEASE" "$NODE_VERSION" "$NODE_SHA256" "$UV_SHA256"
```

`resume` requires the original immutable pipeline intent and builder identity.
A terminal failed build can be archived outside the delegated releases directory
under the release-parent lock before retry; active or ambiguous builds are refused.
Failed output and its terminal receipt are preserved, not deleted. A verified
completed build may be sealed and installed without rebuilding. Completed
installation resumes verify the existing installation instead of reinstalling. Existing `--development-installer`, explicit orchestration stages
and `--development-flow` retain their original behavior. Neither this
dispatcher nor the other development stages enables services, configures
tunnel credentials or constitutes ChatGPT client acceptance or production
qualification.

The additional `--development-flow fresh|resume|status|verify` entry drives the existing guarded install decision for a **prebuilt and sealed** release and emits a component qualification report. It never builds as root, seals an untrusted release automatically, starts local services, configures tunnel credentials, or asserts ChatGPT OAuth acceptance. Full build and seal still require the separately authorized unprivileged/root stages above. For example: `sudo bash install.sh --development-flow fresh "$RELEASE" "$NODE_VERSION" "$NODE_SHA256" "$UV_SHA256"`.\n\n`report` distinguishes `local_backend_mcp=qualified` from `chatgpt`, `tunnel`, `browser`, `plugin` and `production`, which remain `NOT_QUALIFIED`. Tunnel setup requires the interactive `--configure-tunnel` flow with a tunnel ID and restricted runtime key; browser pairing and public plugin/OAuth setup require explicit user consent/credentials. No live tunnel connectivity or ChatGPT acceptance is claimed by local qualification. `RELEASE_QUALIFIED=false` and the production ELK gates remain unchanged.

## 1. What the three repositories do

| Repository | Responsibility | Source |
|---|---|---|
| [heidi-dang/computer](https://github.com/heidi-dang/computer) | Python/ASGI **CPTR backend**: workspaces, identity, scoped Control API, persistence, agents/commands, verification, browser control, durable Workbench streams, /mcp UI data | `computer/README.md`, `computer/docs/control-plane.md` |
| [heidi-dang/chatgpt-computer-plugin](https://github.com/heidi-dang/chatgpt-computer-plugin) | Thin Node/TypeScript public **MCP adapter**: MCP `2026-07-28`, OAuth assertions, transport, schemas, Apps Workbench, HTTP/WebSocket browser-device proxy | `chatgpt-computer-plugin/README.md` |
| [heidi-dang/chatgpt-chrome-extension](https://github.com/heidi-dang/chatgpt-chrome-extension) | MV3 Chrome extension: explicitly paired user browser device, debugger lease and handoff, Chrome visual/control channel | `chatgpt-chrome-extension/README.md` |

The adapter is **not** the authoritative execution server. Its `CPTR_API_TOKEN` is a scoped, server-side credential passed to the backend `/api/control/v1` and **must never be forwarded** to a ChatGPT client or Chrome extension. The extension does not receive the MCP bearer. All three repos contain `contracts/browser-protocol-v1.json`: keep the three manifests and wire implementations compatible.

### Network diagram (single VM)

```text
ChatGPT / Claude / Gemini / Grok
       │ OAuth + MCP HTTPS
       ▼
Cloudflare DNS/TLS/WAF + Access Managed OAuth (mode A)
       │
       ▼
Caddy :443 -- reverse_proxy --> Node MCP :8787 (loopback)
                                   │ scoped Control API bearer (server-side)
                                   ▼
                            CPTR Python :8000 (loopback)
                                   │
                        workspace / database / live sessions
                                   │
             optional Chrome device pairing/WebSocket via MCP proxy
                                   ▼
                          user Chrome extension
```

**Alternative native OAuth (mode B):** Cloudflare still fronts HTTPS/WAF, but the Node adapter owns OAuth metadata, authorization, token, refresh, revocation, and DCR; Cloudflare Access protects the **interactive `/oauth/login` step only**. Do not repoint a Managed OAuth `/mcp` Access application to native mode to fix login errors.

### Split-host topology

Keep the Node MCP adapter on an Internet-facing Cloudflare-protected host and the CPTR backend on a **private network** (VPN/private IP/TLS-authenticated tunnel). Set `CPTR_BASE_URL` to that private, authenticated backend origin. Verify token scope, firewall reachability, stream/websocket timeouts, and end-to-end latency. **Do not expose port 8000 directly to the Internet merely to make the adapter work.** The previous environment used AWS for the public MCP service and a separate backend host; GCloud can also run both services standalone.

### Observed infrastructure snapshot (not a desired-state specification)

Inspected from the current GCloud CPTR machine on 2026-10-08:

- Systemd: `cptr-backend.service` and `cptr-mcp.service` **active**; sandbox broker service was **inactive**.
- Backend listens on loopback `127.0.0.1:8000`, adapter on `127.0.0.1:8787`; both local readiness endpoints returned HTTP **200** during inspection.
- Caddy routes `gcloud.tnaprovider.com.au` → `127.0.0.1:8000` and `gcloud-cptr.tnaprovider.com.au` → `127.0.0.1:8787`.
- Backend systemd WorkingDirectory: `/srv/cptr/backend-deploy/current`. MCP WorkingDirectory: `/srv/cptr/releases/818b9c2990d1226de7b914048d66d027f23817bd`; its EnvironmentFile path is `/etc/cptr/mcp.env`. These are **existing-host details**, not paths a fresh install must copy.
- Live plugin reports **v1.4.7**, release `818b9c2990d1226de7b914048d66d027f23817bd`, compact **16 registered tools**, MCP `2026-07-28`. Older checked-out README/release-gate documents say **18 compact tools**: **do not hardcode the stale count**; resolve the version/contract from the exact source and live `/health` verifier.
- Locally inspected repository checkouts were **not** all on main: plugin `96eb89c24d5c` (`fix/chatgpt-ui-progress-20260908`); backend `f5a5ba9e5628` (`feat/capability-os-gap-closure-20260909`); extension `1f4d61d746c7` (`main`). Their local main refs likewise do **not** establish latest remote main.
- Public `https://mcp.tnaprovider.com.au/mcp` returned **HTTP 401** with Cloudflare `/.well-known/cloudflare-access-protected-resource/mcp` metadata; the metadata endpoint returned **200**. One public `/health` check **timed out**. The production edge is **not fully qualified** by these probes.

**Important:** No Cloudflare dashboard policy export, complete AWS inventory, credential restore rehearsal, or new VM deployment is proven by this snapshot. Inspect those live at installation time.

## 2. Prerequisites and safety

For Debian/Ubuntu Linux (adapt service manager/packages for another OS):

- Dedicated non-root service account (example `cptr`), supported Python (backend declares `>=3.10`; Docker runtime uses **3.12**), `uv` locked dependency manager.
- **Node.js 22+** and npm. The extension explicitly requires Node >=22. Use an actively supported Node release and verify compatibility against lockfiles; avoid undocumented global package drift.
- Git + GitHub authorization to the **private** source repos, Caddy or another correctly configured TLS reverse proxy, DNS control in the intended Cloudflare account.
- One HTTPS **canary hostname** with a valid origin certificate; outbound HTTPS; network policy allowing inbound 443 (and 80 if using HTTP-01). Only SSH from trusted/admin sources. No public 8000/8787 exposure.
- Storage for durable CPTR database, app identity/secret state, browser session metadata, logs, MCP live-ticket SQLite DB, optional native OAuth DB. Preserve backups encrypted and access-controlled.
- **Least privilege:** do not copy root credentials to ChatGPT or Git. Do not reuse leaked tokens or private keys, and do not put credentials in shell history, source, CI logs, or this guide.

Minimum host bootstrap (requires an administrator to execute **on the destination VM**):

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git build-essential \
  python3 python3-venv caddy
# Install Node 22+ from an approved maintained distribution, and uv
# from its official documented installer/package source. Verify versions:
node --version
npm --version
python3 --version
uv --version
caddy version
sudo useradd --system --create-home --shell /bin/bash cptr 2>/dev/null || true
sudo install -d -o cptr -g cptr -m 0750 /opt/cptr
sudo install -d -o cptr -g cptr -m 0700 /var/lib/cptr
sudo install -d -o cptr -g cptr -m 0700 /var/lib/cptr/mcp
sudo install -d -o root -g cptr -m 0750 /etc/cptr
```

The example uses `/opt/cptr` as a **new VM** root; adjust for your actual ownership and directory policy. Do not run a broad chown/reset against an existing deployment.

## 3. Clone an exact, mutually compatible source tuple

```bash
sudo -u cptr -H bash
cd /opt/cptr
git clone https://github.com/heidi-dang/computer.git
git clone https://github.com/heidi-dang/chatgpt-computer-plugin.git
git clone https://github.com/heidi-dang/chatgpt-chrome-extension.git

# For fresh deployment, choose/record known-compatible IMMUTABLE 40-char SHAs.
# Substitute reviewed SHAs, rather than blindly assuming current main is compatible.
git -C computer checkout --detach <BACKEND_VERIFIED_SHA>
git -C chatgpt-computer-plugin checkout --detach <PLUGIN_VERIFIED_SHA>
git -C chatgpt-chrome-extension checkout --detach <EXTENSION_VERIFIED_SHA>

for repo in computer chatgpt-computer-plugin chatgpt-chrome-extension; do
  git -C "$repo" status --short
  git -C "$repo" rev-parse HEAD
done
cmp computer/contracts/browser-protocol-v1.json \
    chatgpt-computer-plugin/contracts/browser-protocol-v1.json
cmp computer/contracts/browser-protocol-v1.json \
    chatgpt-chrome-extension/contracts/browser-protocol-v1.json
```

**Do not treat the observed GCloud MCP release SHA as a complete three-repo compatibility tuple.** Use release CI/cross-repo qualification evidence. If cloning private repos via `gh`, provision a minimally scoped deployment credential via the destination host's secure identity store; never embed PATs in clone URLs.

## 4. Build and initialize CPTR backend

The checked-out backend's `pyproject.toml`/`uv.lock` and SvelteKit frontend `cptr/frontend/package-lock.json` are the dependency sources of truth.

```bash
cd /opt/cptr/computer/cptr/frontend
npm ci
npm run build

cd /opt/cptr/computer
uv sync --frozen --all-extras
# A smoke-start on loopback (use a managed service below for regular operation):
./.venv/bin/cptr run --host 127.0.0.1 --port 8000 --headless
```

If optional Python packages require additional OS libraries, resolve dependencies using the repo's Dockerfile/CI evidence rather than disabling functionality silently. On first boot, complete CPTR's normal admin/onboarding flow at an **authenticated/private** UI URL; do not publish an uninitialized admin UI. Confirm that app database migrations complete before enabling public traffic. CPTR currently has a **single-process ownership boundary** for commands/browser sessions: do **not** increase Uvicorn workers to improve throughput without an explicitly qualified shared execution plane.

### Create the backend Control API key

Use the authenticated CPTR admin UI **Admin → Gateway → API keys** to create the adapter's credential. Record its value **once in a secret manager**. Scope the key to intended operations; the backend authorizes all calls. The current control-plane defaults include:

```text
workspace:read   memory:read     task:read       task:write
autonomous:run   git:read        coding:read     coding:write
command:execute  mcp:traffic:write
mcp:activity:write       mcp:diagnostics:write
```

Grant `command:external` only when the MCP adapter actually needs network-capable commands. Grant `capability:read`, `capability:write`, and `capability:execute` **as a complete explicitly authorized bundle** only when Capability OS functionality is required. Do not grant root/system administration, credential modification, deployment or destructive authority by default. The plugin's server-to-server `CPTR_API_TOKEN` is this **backend** key, **not** Cloudflare's OAuth token.

### Example backend systemd unit

Create the file `/etc/systemd/system/cptr-backend.service` through your VM provisioning workflow:

```ini
[Unit]
Description=CPTR backend
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=simple
User=cptr
Group=cptr
WorkingDirectory=/opt/cptr/computer
EnvironmentFile=/etc/cptr/backend.env
ExecStart=/opt/cptr/computer/.venv/bin/cptr run --host 127.0.0.1 --port 8000 --headless
Restart=on-failure
RestartSec=15
UMask=0077
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
```

`/etc/cptr/backend.env` must exist and be readable by the service account; configure stable CPTR data directory and signing/encryption secrets following the **checked-out backend's actual settings**, not guessed names. Set ownership e.g. `root:cptr`, mode `0640`. CPTR encrypted provider settings may become unreadable if the relevant JWT/encryption secret changes; preserve its original key or intentionally re-enrol credentials. Never invent/overwrite a prior production identity secret.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now cptr-backend
systemctl is-active cptr-backend
curl --fail --silent http://127.0.0.1:8000/api/health/ready
```

If that endpoint fails or migrations fail, **stop** before progressing to MCP/Cloudflare. Tail bounded logs via `journalctl -u cptr-backend -n 100 --no-pager` and redact any sensitive values before sharing.

## 5. Build and configure the public MCP adapter

```bash
cd /opt/cptr/chatgpt-computer-plugin
npm ci
npm run typecheck
npm test
npm run build
# Run aggregate cross-repo checks with the other checked-out sibling repos:
npm run check:cross-repo-contract
```

The adapter forwards Control API requests to `CPTR_BASE_URL`; it does not start/replace the backend. Create `/etc/cptr/mcp.env` using a secured secret manager or editor (**never commit it**):

```dotenv
NODE_ENV=production
HOST=127.0.0.1
PORT=8787
CPTR_BASE_URL=http://127.0.0.1:8000
CPTR_API_TOKEN=<BACKEND_SCOPED_CONTROL_API_KEY>
PUBLIC_ORIGIN=https://mcp-canary.example.com
MCP_OAUTH_RESOURCE=https://mcp-canary.example.com/mcp
MCP_ALLOWED_ORIGINS=https://chatgpt.com,https://chat.openai.com,chrome-extension://jgffclmbhhlgoloondkchodehenicfbl
CPTR_MCP_TOOL_SURFACE=compact
CPTR_LIVE_TICKET_SECRET=<GENERATE_NEW_RANDOM_AT_LEAST_32_CHARS>
CPTR_LIVE_TICKET_DB=/var/lib/cptr/mcp/live-ticket.sqlite
CLOUDFLARE_ACCESS_ISSUER=https://<YOUR-TEAM>.cloudflareaccess.com
CLOUDFLARE_ACCESS_AUDIENCE=<EXACT_ACCESS_APP_AUD>
CLOUDFLARE_ACCESS_JWKS_URI=https://<YOUR-TEAM>.cloudflareaccess.com/cdn-cgi/access/certs
MCP_OAUTH_ALLOWED_EMAIL=<OPERATOR_EMAIL>
MCP_OAUTH_SCOPES=
```

The origin allowlist must match **actual** required HTTP(S) origins; add only observed, reviewed origins. The above Chrome extension ID is the signed CPTR Live Computer example from the inspected code/docs; verify it against the deployed extension's release manifest. Do not include wildcards. Production fails closed if `PUBLIC_ORIGIN` or `MCP_ALLOWED_ORIGINS` is absent. Do **not** enable hot reload in production.

- `CPTR_LIVE_TICKET_SECRET` must be a stable cryptographically random secret (minimum 32 characters), protected independently from Git.
- `CPTR_LIVE_TICKET_DB` must live outside immutable release directories, owned/writeable by `cptr`; preserve it and the ticket key together across regular restarts, upgrades, and rollbacks.
- `MCP_ACCESS_TOKEN` is **optional** for narrow trusted operator/direct-origin smoke tests; **not** the Cloudflare Managed OAuth public path.
- In **Managed OAuth** mode (recommended to reproduce existing production), leave `MCP_NATIVE_OAUTH_SECRET` **unset** and have Cloudflare own the public OAuth challenge.
- In **native OAuth** mode, set `MCP_NATIVE_OAUTH_SECRET` (32+ characters), `MCP_NATIVE_OAUTH_DB` (durable), optional `MCP_NATIVE_OAUTH_ISSUER` and `MCP_NATIVE_OAUTH_SCOPES`, and maintain Cloudflare Access validation for `/oauth/login`. Never enable both competing edge modes accidentally.
- Set the exact Cloudflare JWT issuer/audience/JWKS details from the *new* Access app, not the old app or a guess. The origin validates the signed Access assertion, not an untrusted email header.
- Keep §MCP_OAUTH_SCOPES§ empty for Managed OAuth **unless** a required scope claim is observed and verified; the source-tracked §.env.example§ leaves it empty. Configuring an unsupported scope may reject legitimate Cloudflare assertions.
- A separate MCP bearer/client token is **not** a substitute for the backend `CPTR_API_TOKEN`; the two trust domains must stay separate.

Example `/etc/systemd/system/cptr-mcp.service`:

```ini
[Unit]
Description=ChatGPT CPTR MCP adapter
Wants=network-online.target cptr-backend.service
After=network-online.target cptr-backend.service
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=simple
User=cptr
Group=cptr
WorkingDirectory=/opt/cptr/chatgpt-computer-plugin
EnvironmentFile=/etc/cptr/mcp.env
ExecStart=/usr/bin/node /opt/cptr/chatgpt-computer-plugin/dist/server/index.js
Restart=on-failure
RestartSec=15
UMask=0077
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
```

Replace `/usr/bin/node` with the verified absolute `command -v node` on that VM. For a split-host setup **remove the backend dependency** from this MCP unit and use authenticated, private backend routing; do not blindly apply the same `Requires/After` relationship across different hosts.

```bash
sudo chown root:cptr /etc/cptr/backend.env /etc/cptr/mcp.env
sudo chmod 0640 /etc/cptr/backend.env /etc/cptr/mcp.env
sudo systemctl daemon-reload
sudo systemctl enable --now cptr-mcp
systemctl is-active cptr-mcp
curl --fail --silent http://127.0.0.1:8787/health
```

**Release discipline:** production should use immutable release directories with a single authoritative systemd drop-in, build-before-switch, pinned `GIT_COMMIT_SHA`, and saved previous releases. The examples above are a transparent **initial single-VM bootstrap**, not a replacement for the repository's existing immutable promotion scripts/gates.

## 6. Reverse proxy, HTTPS and Cloudflare routing

### Caddy (single VM)

After DNS/certificate planning, point a **canary** hostname to the MCP loopback listener. Example `/etc/caddy/Caddyfile` blocks:

```caddyfile
mcp-canary.example.com {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8787
}

# Optional backend UI: protect with separate access policy or private network.
backend-canary.example.com {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8000
}
```

For real deployments, merge into the existing config **without overwriting other sites**. Validate before reload:

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
curl --fail --silent https://mcp-canary.example.com/health
```

Caddy certificate issuance depends on DNS, inbound routing, ACME challenges, and the Cloudflare proxy/TLS configuration. Establish **Full (strict)** with a valid origin certificate; use a suitable ACME HTTP-01/DNS-01 or Cloudflare Origin CA strategy as actually supported. Do **not** disable TLS verification, choose Flexible SSL, or enable unbounded proxy timeouts. Ensure SSE and browser WebSocket upgrades traverse the proxy without buffering or credential forwarding. **Cloudflare Tunnel** to a loopback origin is a valid alternative to opening inbound 80/443; pin the tunnel route to the intended hostname/service and test the same protocol gates.

### Cloudflare DNS

In the correct zone, create a **new canary** hostname (proxied orange cloud A/AAAA or the correct tunnel CNAME) pointing only to the intended origin. Confirm public DNS, host TLS certificate, HTTPS redirects, TLS mode, and WAF/rate-limit behavior. Avoid a conflicting A/AAAA record, wrong origin port, unconditional HTML redirect, or overlapping Access apps on the MCP discovery endpoints.

### Cloudflare Zero Trust Access — **Mode A: Managed OAuth**

This reproduces the **observed production public** `mcp.tnaprovider.com.au` OAuth topology, using a **new canary app/hostname**:

1. In Cloudflare Zero Trust, create a self-hosted Access application with the **exact MCP public hostname and `/mcp` destination/path**. Configure a least-privilege Allow policy (operator identity/IdP) and explicit session duration. Record the app **AUD tag** and Access team **issuer** in your secure deployment inventory.
2. Enable the Cloudflare **Managed OAuth for MCP** feature on that Access application. Cloudflare must own the public MCP `401` protected-resource challenge; the Node plugin separately verifies the forwarded, signed `Cf-Access-Jwt-Assertion`.
3. Configure **Dynamic Client Registration (DCR)** and redirect URI policy for each actual client. Hosted callbacks must be **exactly allowlisted**. Permit localhost/loopback redirect callbacks only for supported CLI/native applications; do not turn on arbitrary wildcard callbacks.
4. Critically, test **both DCR and authorization** with the **same** registered redirect URIs. A successful HTTP 201 registration can still fail at the authorization policy stage.
5. Keep standard Cloudflare WAF/rate limits/TLS protections. If a rule challenges valid `/mcp`/OAuth traffic with HTML or blocks a client, identify the precise rule and narrowly exclude the OAuth route or detection signature; don't globally disable WAF protection.
6. Preserve `/health` availability for the intended canary and confirm unauthenticated `/mcp` responds with `401` and `WWW-Authenticate: Bearer ... resource_metadata="https://<HOST>/.well-known/cloudflare-access-protected-resource/mcp"`, not a login HTML page or unexplained 403.
7. Keep Managed OAuth's own authorization-server metadata and token issuance at Cloudflare. **Do not** move the Access application to `/oauth/login` in this mode.

### Cloudflare Zero Trust Access — **Mode B: native OAuth (separate migration)**

Use only when explicitly designing a different topology: Access protects `/oauth/login` identity confirmation, while MCP/OAuth discovery/registration/token handlers reach the **native adapter** through Cloudflare WAF/TLS without Access interception:

```text
/mcp
/.well-known/oauth-protected-resource/mcp
/.well-known/oauth-protected-resource
/.well-known/oauth-authorization-server
/oauth/register
/oauth/authorize
/oauth/token
/oauth/revoke
/health
```

Set `MCP_NATIVE_OAUTH_SECRET`/`MCP_NATIVE_OAUTH_DB` and verify CIMD, DCR, authorization code + PKCE S256, exact RFC 8707 resource indicator, bounded resource-bound access tokens, refresh token rotation/family reuse revocation, and explicit redirect allowlists. **Never publish `/oauth/login` without the verified Access assertion policy**. Test the full client flow before any hostname cutover.

### Common OAuth client setup

- **ChatGPT Official:** add the deployed `https://<HOST>/mcp` under the ChatGPT plugin/connector flow (Developer Mode when required); complete OAuth through the actual host UI. A server cannot force a host-side schema refresh. After MCP action changes, use **Settings → Apps / Plugins → CPTR Computer → Manage / Action control → Refresh** (labels can change by client release), reapprove and call `cptr_plugin_update(action="verify_server")`.
- **Claude:** register connector using its **actual** hosted/native callback. Do not guess.
- **Gemini CLI:** verify native loopback callback behavior and OAuth discovery/version; register explicitly where client requires a public client ID.
- **Grok:** source repo documents observed `https://grok.com/connectors-oauth-exchange-code/`; verify the **current** callback including trailing-slash normalization before allowlisting.
- Existing `chatgpt-computer-plugin/docs/mcp-connectors.md` documents the `npm run connector:register` discovery/registration command, plus `CPTR_CONNECTOR_NAME`, `CPTR_CONNECTOR_REDIRECT_URIS`, and `CPTR_CONNECTOR_APPLICATION_TYPE`. Do not put secret tokens in registration scripts.

## 7. Browser extension (optional but part of full platform)

```bash
cd /opt/cptr/chatgpt-chrome-extension
npm ci
npm run check
# npm run build emits dist/ for unpacked Chrome installation.
```

In normal user Chrome: `chrome://extensions` → Developer mode → Load unpacked → choose the produced `dist/` folder. In extension options, configure the **trusted MCP/CPTR origin** appropriate for the selected browser-device architecture. The Node origin forwards **only** `/api/browser-device/v1/*` HTTP/WebSocket traffic to the backend; it strips MCP bearer, cookies, Cloudflare Access assertion, upstream CORS and `Set-Cookie`. Grant Chrome host access only to approved origins.

Use CPTR authenticated browser-device controls to request a challenge, approve its exact opaque pairing ID, and claim a device credential from the extension. **Never transfer existing device credentials into Git or plaintext backup scripts.** Use new pairing on a new user machine. Verify session attachment, screenshot masking, human takeover/return, epoch fencing, reconnection and final debugger detachment. Arbitrary file uploads via `DOM.setFileInputFiles` are intentionally unsupported; use the human file picker instead.

## 8. Release tests and acceptance gates

### Per-repo gates

```bash
cd /opt/cptr/chatgpt-computer-plugin
npm run typecheck && npm test && npm run build
npm run check:cross-repo-contract

cd /opt/cptr/computer
uv run --frozen python -m pytest -q tests/test_browser_protocol_contract.py
# Run full affected/backend CI suites appropriate to the pinned revision.

cd /opt/cptr/chatgpt-chrome-extension
npm run check
```

### Live local readiness

```bash
systemctl is-active cptr-backend cptr-mcp caddy
curl --fail --silent http://127.0.0.1:8000/api/health/ready
curl --fail --silent http://127.0.0.1:8787/health
# Observe only selected public status/headers; do not include Authorization:
curl --silent --show-error --include --max-time 15 https://mcp-canary.example.com/mcp
```

For the **managed** edge, `/mcp` should challenge unauthenticated clients with Cloudflare RFC 9728 metadata. For native mode, the native RFC 9728 path should be advertised instead. Never hardcode exact tool counts from a stale README; inspect deployed `/health` and the verifier corresponding to the selected source SHA.

### Public-edge OAuth qualification

From the pinned plugin checkout, with the **actual** provider/client redirect metadata:

```bash
export CPTR_DEPLOYED_MCP_URL=https://mcp-canary.example.com/mcp
export CPTR_DEPLOYED_PUBLIC_ORIGIN=https://mcp-canary.example.com
export CPTR_EDGE_AUTH_MODE=cloudflare-managed
export CPTR_EXPECTED_RELEASE_SHA=<EXACT_DEPLOYED_PLUGIN_FULL_SHA>
# Set CPTR_EDGE_DCR_CLIENTS_JSON via secure configuration:
# JSON array [{ "client_name":"...", "redirect_uris":["https://..."], "application_type":"web" }]
npm run check:public-edge
```

**Note:** The public-edge qualification script performs **real dynamic client registration** and authorization-stage probes. Run it against your new, isolated app or intentionally during an authorized production qualification window. It is not a read-only endpoint probe.

### Authenticated exact-SHA MCP qualification

Run the plugin's `npm run check:deployed-contract` only after obtaining a legitimate token for the **selected** edge architecture. In **Managed OAuth**, use a **short-lived Cloudflare Managed OAuth client access token**, e.g. via the repository's manual `managed-oauth-authenticated-contract` GitHub Actions workflow, never a direct backend/static bearer to bypass Access. The verifier requires `CPTR_DEPLOYED_MCP_URL`, `CPTR_DEPLOYED_MCP_TOKEN` (obtained by the intended authorized path), `CPTR_EXPECTED_RELEASE_SHA`, and `CPTR_EXPECTED_TOOL_SURFACE=compact`.

The verifier tests MCP `2026-07-28`, release SHA, tool list/schema, Apps Workbench CSP/resource, production dev-route rejection and application version. Do not claim production success solely because `/health` is green.

### Real-client acceptance

1. Connect and reauthenticate **ChatGPT Official** on desktop and iOS; confirm the connector is not using an old frozen tool snapshot.
2. Read a workspace, run a safe read-only command, see **one** Live Terminal, verify SSE replay on reconnection and cancellation/restart recovery.
3. If extension is installed, list paired devices; open a dedicated Chrome session, interact safely, hand off to human, then release debugger lease.
4. Verify credential redaction (no raw OAuth code/verifier/access token/cookie/device secret in logs).
5. Test provider OAuth callbacks (ChatGPT, Claude, Gemini, Grok) only for explicitly required clients.
6. Compare actual production release SHA against intended immutable SHA; record the **three** repository SHAs separately. Label untested mobile/browser/edge surfaces honestly.

## 9. Backup and disaster recovery

**Back up secrets and persistent state separately, encrypted and access controlled:**

- CPTR SQLite/DB plus WAL/SHM handling (prefer a consistent SQLite online backup) and user configuration; credential encryption/JWT secret; workspace metadata; owner IDs; task/event/evidence and browser metadata as required by recovery goals.
- MCP live-ticket SQLite database **and its exact secret**. On restart, missing DB/key can invalidate active Live Workbench cards.
- If native OAuth is selected: persistent OAuth DB and the matching signing/encryption secret; refresh-token sessions may be lost on an uncoordinated restore.
- Server reverse proxy config, systemd units/drop-ins, domain/Cloudflare Access app configuration, WAF/DNS/tunnel identifiers (export **identifiers only** to docs, secrets to secure backup).
- Source SHA tuple, release manifest/CI artifacts, extension release/build identity, protocol manifest, verification evidence, approved rollback SHA.

**Fresh-VM restore order:** (1) provision secure host and private data storage, (2) restore encrypted backend state/keys with ownership fixed, (3) run migrations from matching compatible revision, (4) restore MCP durable ticket state/keys if reusing sessions, (5) deploy and qualify canary OAuth app/hostname, (6) re-pair Chrome devices as needed, (7) run full gates, (8) approve DNS/production traffic cutover separately.

A **clean install** that does not restore old state must explicitly create **new** app identity/secrets/API keys and reauthorize clients. Do not claim it preserves prior ChatGPT sessions or historical workspace/agent state.

### Rollback

Keep the prior immutable backend/MCP releases. On a failed gate: stop traffic or restore canary routing, select the **last independently qualified compatible tuple** with one authoritative service config, restart, then re-run **public OAuth + exact-SHA contract** and browser/ChatGPT acceptance. Database down-migrations and secret rotations must **not** be guessed or done as routine rollback. Preserve forensic evidence and do not overwrite existing user work.

## 10. Troubleshooting and pitfalls

| Symptom | Start with | Avoid |
|---|---|---|
| `/mcp` returns 403/HTML or ChatGPT OAuth fails | Cloudflare Access app **path/mode**, WAF rule, actual `401` resource metadata, issuer/audience, callback registration AND authorization | Turning off Managed OAuth, disabling WAF globally, using static bearer to bypass Access |
| DCR succeeds, then login rejects redirect | Compare same exact URI, slash, application type and allowed-callback policy on **authorization** | Wildcarding every callback |
| 401 at origin despite Access login | Verify signed `Cf-Access-Jwt-Assertion` issuer/audience/JWKS/allowed email and explicit identity policy | Trusting bare `Cf-Access-Authenticated-User-Email` headers |
| Plugin tools stale in ChatGPT | Query `cptr_plugin_update(status)`, `/health`, release SHA and host-side **Refresh/review** | Assuming restart forces ChatGPT schema refresh |
| Terminal stuck reconnecting after restart | MCP/CPTR live state DB persistence, ticket secret stability, stream auth, SSE/proxy buffering/replay | Rotating live-ticket key casually |
| Backend 503/readiness fails | SQLite migration/permissions, backend service logs, data-dir owner and stable encryption key | Reinstalling over database or deleting WAL files blindly |
| Browser connects but unusable | Host origin allowlist, exact extension release ID, `/api/browser-device/v1` WebSockets, pairing, lease epoch, device claims | Sending bearer/cookies to extension or arbitrary CDP |
| High latency/duplicate events | Measure transport, bridge, SSE dedupe/backpressure; verify end-to-end iOS behavior separately | Increasing Uvicorn workers without execution-plane ownership |
| Repo tests/build incompatible | Verify exact Git SHA tuple, lockfiles, Node/Python runtimes, browser manifest parity | Editing tests to mask contract drift |
| Public `/health` times out | Trace DNS → Cloudflare → origin Caddy → Node listener and route-specific WAF; compare loopback health | Declaring the entire edge healthy from one `401` probe |

## 11. Security non-negotiables

- Never commit `.env`, access tokens, PATs, private cert keys, API credentials, JWT/Live Ticket/OAuth signing keys, SQLite production databases, Chrome credential material, shell history dumps, or logs containing secrets. **Private GitHub repositories are not secret vaults.**
- Deploy with a dedicated unprivileged service identity; prefer localhost sockets/private backend transport; explicitly authorize outbound network/external commands and privileged operations; do not enable CPTR root guards to avoid setup effort.
- Preserve server-derived workspace/owner/permission enforcement, OAuth PKCE and exact audience binding, browser lease fencing, independent backend token validation, and clean separation of client vs backend authority.
- Avoid Cloudflare Access paths that intercept OAuth metadata with an HTML form. Verify **both** WWW-Authenticate discovery and client authorization in the selected edge mode.
- If credentials have been accidentally shared in chats or logs, treat them as exposed and follow a separately authorized revocation/replacement plan; do not propagate them into this repository.
- **Operations that require separate explicit authorization:** production DNS switch, merging into another repo, deploying/restarting existing production services, destructive cleanup, credential rotation, deleting live data, Cloudflare policy changes on a production app.

## 12. Canonical references and change maintenance

Read current source before each new installation, especially:

- [Plugin setup README](https://github.com/heidi-dang/chatgpt-computer-plugin/blob/main/README.md)
- [Plugin cross-repo release gate](https://github.com/heidi-dang/chatgpt-computer-plugin/blob/main/docs/cross-repo-release-gate.md)
- [Plugin OAuth connector guide](https://github.com/heidi-dang/chatgpt-computer-plugin/blob/main/docs/mcp-connectors.md)
- [Plugin `.env.example`](https://github.com/heidi-dang/chatgpt-computer-plugin/blob/main/.env.example)
- [CPTR backend README](https://github.com/heidi-dang/computer/blob/main/README.md)
- [CPTR backend Control API/authorization](https://github.com/heidi-dang/computer/blob/main/docs/control-plane.md)
- [Chrome extension README](https://github.com/heidi-dang/chatgpt-chrome-extension/blob/main/README.md)
- [Cloudflare Access docs](https://developers.cloudflare.com/cloudflare-one/identity/)
- [Caddy documentation](https://caddyserver.com/docs/)
- [uv documentation](https://docs.astral.sh/uv/)

These `main` links are convenient navigation, **not** immutable evidence. A production run must capture source commit SHAs, actual environment/tool versions, tested host, OAuth/DCR callback policy, cloud routing, release artifacts, timestamps, and pass/fail evidence. Update this runbook by PR when setup procedures materially change.
