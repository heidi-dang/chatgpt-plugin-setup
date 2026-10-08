# Fresh-VM verification and release evidence checklist

> Keep evidence from the **actual target host/release**, not from a different VM. Mark each row PASS / FAIL / PENDING / SKIPPED / BLOCKED; capture commands, timestamp, tool version and sanitized output. Production and mobile acceptance require their **own** evidence.

## A. Inventory and safety

- [ ] Hostname, OS, CPU architecture, clock/timezone, IP, DNS, approved ingress/egress and VM identity captured.
- [ ] Existing worktrees, dirty files, services, ports, data files, Cloudflare zones and previous release recorded **before edits**.
- [ ] Exact immutable **plugin / backend / extension SHA tuple** and source origins recorded; matching browser manifests proven.
- [ ] Backups/restoration authority and production cutover approval stated explicitly.
- [ ] Secret source is secure, per-environment, nonlogged; no plaintext in Git, terminal transcript, GitHub Actions artifacts, CPTR telemetry or chat.
- [ ] New canary FQDN reserved without changing existing production DNS.

## B. Local build and identity

- [ ] Node 22+ and repo lockfile install; plugin `npm ci`, typecheck, tests, build, cross-repo contract pass.
- [ ] Backend checked-out runtime/lockfile supported; frontend SvelteKit compiled; SQLite migration and backend affected tests pass.
- [ ] Extension `npm ci && npm run check` passes (or explicitly SKIPPED if not required).
- [ ] Service user least privilege; backend and MCP directories and environment files readable only as intended.
- [ ] Backend admin/Gateway scoped Control API token created securely; **not** Cloudflare OAuth token.
- [ ] API scopes verified and excessive authority excluded; backend bearer never forwarded to public client.
- [ ] CPTR backend GET `/api/health/ready` locally returns 200 and database is writable.
- [ ] MCP GET `/health` locally returns 200, canonical app/contract release metadata and ready Workbench.
- [ ] Durable CPTR data, Live Ticket SQLite and ticket secret outside immutable release dir; restart recovery verified.
- [ ] One backend process per execution ownership boundary, safe systemd restart limits, exact service WorkingDirectory/ExecStart.
- [ ] Caddy config validates, routes to intended loopback services, and does not publish backend externally by accident.

## C. Cloudflare / OAuth

- [ ] DNS points **canary** to correct origin/tunnel; TLS certificate chain and Full (strict) validated.
- [ ] Correct Cloudflare zone, account, Access team issuer, app AUD and application destination/path captured.
- [ ] Exactly one mode chosen: **Managed OAuth** on Access `/mcp` OR separately qualified **native OAuth** with Access on `/oauth/login` only.
- [ ] WAF, rate-limits, no blanket exception, narrow route rules and no HTML interstitial on protocol endpoints.
- [ ] Unauthenticated MCP returns correct `401` `WWW-Authenticate` RFC 9728 `resource_metadata` for selected mode.
- [ ] Metadata is served with valid HTTPS origin, exact `/mcp` resource URI and authorization server references.
- [ ] Per-client callback URI and application type are sourced from real ChatGPT/Claude/Gemini/Grok clients; no guessed host callbacks.
- [ ] Dynamic client registration passes, **and PKCE authorization-stage redirect acceptance passes**.
- [ ] Resource indicators/issuer/audience/scope binding verified, including negative tests for wrong resource and untrusted JWT.
- [ ] API/WS proxy strips bearer, cookies, Cloudflare assertion and Set-Cookie before reaching extension channel.
- [ ] OAuth credentials, codes, PKCE verifiers, refresh tokens and device credentials absent from logs.
- [ ] Public edge canary performed on intentionally approved app (script performs real DCR).

## D. MCP end-to-end

- [ ] Live deployment release SHA equals exact intended source revision.
- [ ] Correct MCP `2026-07-28` negotiated; surface/tool count derived from **this** version, not stale release docs.
- [ ] Authenticated contract verifier uses legitimate **selected-mode token** (Managed OAuth token through Cloudflare, not origin bearer).
- [ ] Apps Workbench resource, CSP, dev-route 404, single UI owner pass deployed verifier.
- [ ] ChatGPT Official host-side Refresh/review performed **if required**, not claimed as server action.
- [ ] ChatGPT read-only workspace and command invocation succeed; proper owner/workspace authorization enforced.
- [ ] Live terminal SSE and command output appear once; cancellation/reconnect/replay work after service restart.
- [ ] Real iOS ChatGPT app test passed on device (or marked pending — desktop rendering isn't iOS proof).
- [ ] Optional Claude, Gemini CLI and Grok login tested against actual provider callback flows.

## E. Chrome / security / rollback

- [ ] Extension built and loaded in intended Chrome profile; correct ID and origin permissions.
- [ ] Explicit human-approved pairing flow, scoped session attachment and screenshot masking.
- [ ] Agent → human → agent lease epoch fencing; stale command rejected; debugger detached on release.
- [ ] Network/public ports and authorization rules tested; backend 8000/adapter 8787 not unintentionally exposed.
- [ ] Credentials and durable data backed up encrypted with restore-tested procedure (if in scope).
- [ ] Rollback tuple and operational sequence recorded; no secret rotation/down-migration assumed.
- [ ] Full revision+environment+test evidence captured and review/approval gate passed.
- [ ] No live production DNS switch or existing production deployment unless independently approved.

## Copyable completion report

```text
Overall: COMPLETE | PARTIAL | BLOCKED
Target: <VM alias, OS, hostname>
Topology: <single VM | split host>
OAuth: <managed | native>, canary FQDN: <hostname>
Revisions:
  plugin: <40-char SHA>
  backend: <40-char SHA>
  extension: <40-char SHA>
Tests: plugin <result>, backend <result>, extension <result>, browser contract <result>
Local health: backend <HTTP>, MCP <HTTP>
Public edge: discovery <result>, DCR <result>, PKCE callback <result>
Authenticated deployed MCP contract: <result>, surface/version/release <observed>
ChatGPT Desktop: <result>, iOS: <result>
Chrome pairing/handoff: <result or SKIPPED>
Security review: <result>
Open blockers: <list>
Production cutover: NOT AUTHORIZED | AUTHORIZED specifically
Next: <one highest-value action>
```
