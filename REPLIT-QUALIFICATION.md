# Replit development qualification

Run only in an existing approved private development workspace with verified free execution. No Agent, deployment, package installation or host mutation is initiated by this script.

From a clean checkout of the approved revision run:

```bash
bash tests/replit-qualification.sh <approved-full-commit-sha>
```

Exit 78 means offline checks passed but full qualification is incomplete; other nonzero exits indicate a failed prerequisite or test. Never treat 78 as release success.

| Gate | Evidence required |
|---|---|
| Revision and clean checkout | Exact SHA and git status before and after |
| Offline regression | Existing development-checks.sh passes |
| Environment | UID, PID 1, tool availability and versions; availability is not privilege proof |
| Privileged installer | Separate disposable root-capable host test |
| Runtime and authenticated MCP | Actual service and authenticated discovery logs |
| Backup/restore and rollback | Isolated fixture and verified restored state |
| Reboot and power loss | Actual supported host lifecycle evidence |
| Public OAuth and live client | Separately approved test endpoint and client evidence |

All gates except the offline checks and revision inspection remain NOT_RUN by this script. GitHub Actions privileged fixtures are not Replit host evidence.
