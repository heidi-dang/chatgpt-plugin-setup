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
