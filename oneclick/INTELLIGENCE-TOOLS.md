# Local repository intelligence and Python language server

OneClick development bootstrap and the installer host-resource adapter ensure
FDX and Pyright after host provisioning. Their managed runtime is separate from
the immutable CPTR release and pinned Node/UV toolchain, under
`/opt/cptr-intelligence`. Root-owned launchers in `/usr/local/bin` are available
to the CPTR service's existing sanitized PATH without restarting it.

On an installation created by an older installer, the operator can run:

```sh
sudo bash install.sh --intelligence-tools ensure-all
sudo bash install.sh --intelligence-tools verify-all
```

The Pyright package is the official Microsoft npm artifact, pinned by version,
exact size and SHA-256. Extraction refuses traversal, duplicates, links and
special files. Its launchers invoke the verified Node runtime.

FDX is compiled unprivileged from the exact FlowDeck commit and Cargo.lock
specified by `build-fdx-runtime.sh`, using a verified Rust bootstrap and locked
dependencies. The public FlowDeck 2.5.0 npm binary reports the same FDX version
but does not support the CPTR-required daemon protocol; do not substitute it.
Before publication, the rebuilt native binary must advertise daemon protocol
2 and capability contract 1 and successfully negotiate read-only intelligence
as the CPTR service user. The locally generated digest and source/toolchain
binding are retained in a root-owned receipt. Existing verified generations
are reused; unrelated executables are never overwritten.

The first uncached FDX compile adds build time. It does not imply release,
browser, OAuth, gVisor or fresh-install timing qualification. A signed
prebuilt distribution needs its own release approval and provenance gates.

## Multilingual dependency and semantic intelligence

The native build additionally verifies and applies the pinned FDX dependency
and semantic-query patch to the exact upstream Git tree. It fixes static
absolute/relative Python imports, JS/TS re-exports and literal imports, Rust
crate-qualified/grouped imports, and indexes inbound relationships once per
batch. The legacy graph is intentionally heuristic: aliases configured outside
the source, runtime imports/macros and unsupported constructs are not a proof
of absence. Use semantic evidence and source search before broad refactoring.

The installer also provisions pinned TypeScript 6.0.3, TypeScript Language
Server 6.1.0, SCIP TypeScript 0.6.2, and Rust Analyzer/Rust source 1.101.0.
The npm tree uses the pinned integrity-bearing lock with install scripts
disabled; Rust comes from the verified official rustup bootstrap and pinned
component binary. Provider executables run as the authorized CPTR identity.
The managed provider tree and immutable generation manifest are separate
from CPTR's sealed release. Existing verified generations are reused.

FDX SCIP semantic providers cover TypeScript, JavaScript and Rust. Python
uses Pyright for LSP and native static file-import analysis, not SCIP semantic
references. Plain-name SCIP lookup requires one unique local definition in a
fresh, matching-language provider. Ambiguous or missing identities retain
conservative structural fallback. Semantic positions are one-based in FDX.
Cold compiler indexes can take longer than warm queries.

Large dependency requests automatically use compact, bounded, snapshot-bound pages. Follow pagination.next_offset and compare snapshot_sha256 until has_more is false; do not interpret a partial page as an exhaustive dependency result. Nested TypeScript configurations and private temporary JavaScript configs support mixed repositories without inserting an inferred config into the source tree. File index freshness is not compiler semantic completeness.

Managed cargo, rustc and tsc launchers are also exposed when an unrelated trusted system compiler is not already present. The compiler toolchain remains in the verified provider generation. Native tree summaries prioritize shallow directories within their output cap so a large sibling cannot hide other repository roots.
