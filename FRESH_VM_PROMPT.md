# Reusable prompt — install CPTR cross-repo on a fresh VM

Copy the prompt below into a new ChatGPT conversation with a connected and explicitly selected **CPTR Computer** session for the destination VM. Supply host/zone information and credentials **via a trusted secret manager or target host**, never by pasting secrets into chat.

## Full deployment prompt

> Inspect and follow the private runbook:
> **https://github.com/heidi-dang/chatgpt-plugin-setup** (README.md and VERIFICATION.md).
>
> I want a fresh-VM installation of my **CPTR cross-repo ChatGPT plugin**.
>
> - **Target:** [SSH alias / VM / OS]
> - **Topology:** [single-host: CPTR backend + Node MCP + Caddy / split-host: Node MCP only, private backend reachable at approved address]
> - **Canary DNS:** [new Cloudflare-proxied canary FQDN]
> - **Edge OAuth mode:** [cloudflare-managed — default for reproducing current production / native — only if explicitly selected]
> - **Backend public UI (if any):** [Access-protected hostname or private-only]
> - **Source tuple:** [verified full SHAs for computer / chatgpt-computer-plugin / chatgpt-chrome-extension, or discover then present compatible tuple]
> - **Required clients:** [ChatGPT Official iOS+web / Claude / Gemini / Grok]
> - **Chrome extension:** [yes/no, machine where Chrome runs]
> - **Cloudflare account/zone:** [account name / zone identifier, no API token pasted]
> **Backup policy:** [new install / restore encrypted named backup, with separate approval for existing data changes].
>
> 1. Inspect destination host, ownership, existing processes, volumes, Git work, firewall, DNS, Cloudflare routing and OAuth Access app. Do not overwrite anything already there.
> 2. Inspect the three repos, lockfiles, MCP `2026-07-28` target, matching browser protocol manifests, current CI/release SHA evidence, and create an installation/rollback plan.
> 3. Provision the least-privilege service account, Node 22+, Python/uv, dependent libraries and Caddy; clone checked-out immutable revisions under isolated directories and build/test every affected component.
> 4. Configure the backend with durable database/secret storage and a narrowly scoped Admin → Gateway Control API credential. Configure the adapter with durable Live Workbench ticket state; never expose backend bearer to OAuth clients/extension.
> 5. Configure an **isolated Cloudflare canary** for the chosen edge mode. For Cloudflare Managed OAuth, Access protects `/mcp`, Cloudflare advertises RFC 9728 metadata, and the adapter validates Cloudflare's signed Access assertion. Explicitly authorize the exact callback URIs per client; verify DCR **and** authorization. Do not globally disable WAF or move Managed OAuth to `/oauth/login`. Native mode has separate exact routing constraints.
> 6. Configure Caddy HTTPS and secure backend reachability; preserve SSE/WebSocket, ensure only selected ports/routes exposed; create bounded-restart systemd units and collect readiness evidence.
> 7. Run full per-repo and cross-repo tests; public OAuth canary; authenticated exact-SHA MCP contract; host-side ChatGPT refresh/review and desktop/iOS smoke; optional browser extension pairing and takeover/release.
> 8. Inspect final diffs and ensure **no secrets/log dumps, DB state, certificates, local env files, or live tickets** are committed or printed. Record commands, component SHAs, app/zone IDs **not secrets**, observed behavior, tests, exceptions and rollback.
>
> **Authorization boundaries:** You may perform read-only inspection and safe, reversible preparation. This instruction **does not** authorize altering existing production DNS, merging or deploying existing production services, exposing/rotating secrets, force-pushing, deleting data, or changing production Cloudflare policies. Stop at those boundaries and report the specific authorization needed. Do not pretend a green `/health` is a qualified end-to-end release.
>
> **Report:** Changed / Verified (local vs canary vs live-client) / Open / Delivery (repo, branch, SHAs, target) / Next. Evidence over assumptions.

## Short prompt after target host is connected

> Set up the CPTR cross-repo platform on this **fresh VM** using my private `heidi-dang/chatgpt-plugin-setup` README and VERIFICATION.md. Use a new canary Cloudflare hostname, Managed OAuth unless I explicitly specify another mode, exact compatible source SHAs, secure secret provisioning, and full backend/MCP/ChatGPT/browser acceptance. Preserve existing host data and stop before any production cutover or destructive action. Report evidence and remaining authorizations.

## Prompt for disaster recovery (different from clean install)

> First inspect my private `chatgpt-plugin-setup` runbook and the designated encrypted backup. Inventory the destination host and existing data. Form a restore plan that pairs each database with its original encryption/signing secrets and matches each source SHA. Validate backup integrity and test restoration on an **isolated** VM before cutover. Do not overwrite production data, rotate credentials, change domains, or replace a live service without fresh operation-specific approval. Prove OAuth, MCP, Workspace, Live Workbench and optional Chrome sessions after recovery.
