# Inspecting sealed releases without mutation

The installer binds the entire sealed release to its canonical SHA-256,
including Git metadata. A Git worktree status query is **not** necessarily
read-only: Git can refresh the stat cache in `.git/index` even when all tracked
content is unchanged. Root can do this to a root-owned sealed release.

Prefer the explicit installer status and verification entry points. Never
run a build, package manager, Git checkout, Git status with optional locks, or
write-capable development command against an installed release.

When inspecting existing source metadata is unavoidable, use read-only Git
commands with optional locks disabled, for example:

```sh
GIT_OPTIONAL_LOCKS=0 git -C "$release/computer" rev-parse HEAD
GIT_OPTIONAL_LOCKS=0 git -C "$release/computer" status --short
```

Do not run these as root unless required by directory permissions; never
treat the status output as proof of release integrity. Prefer an independent
source checkout for development work.

If full release verification detects a mismatch, preserve the committed
journal, source evidence, and changed file; do not recompute or replace the
committed digest merely to make the check pass. A repair must be authenticated
against the original committed full release digest in an isolated namespace
before any live replacement. Retain both versions and reverify after any
authorized exact restoration. If original identity cannot be established,
retain the affected release and qualify a distinct replacement generation.
