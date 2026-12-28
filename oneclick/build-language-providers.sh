#!/usr/bin/env bash
set -euo pipefail
[[ $# == 1 && "$(id -u)" != 0 ]] || exit 77
base="$(realpath -e -- "$1")"
[[ ! -L "$1" && "$(stat -c '%u:%a' "$base")" == "$(id -u):700" ]] || exit 65
umask 077
export PATH=/opt/cptr-toolchain/bin:/usr/bin:/bin
export CARGO_HOME="$base/cargo-home" RUSTUP_HOME="$base/rustup-home"
rustup_sha=dd881cd289f588cae10e098b675fe77e2dc66cba7246a2ef2381f33a0f363c13
lock_sha=05724dc484aa77f94e124fd66b2e122c4556311889abe7ce3072a36671e45461
mkdir -m700 "$base/npm" "$CARGO_HOME" "$RUSTUP_HOME"
cp "$base/intelligence-providers-package.json" "$base/npm/package.json"
cp "$base/intelligence-providers-lock.json" "$base/npm/package-lock.json"
printf '%s  %s\n' "$lock_sha" "$base/npm/package-lock.json" | sha256sum -c
(cd "$base/npm" && npm ci --ignore-scripts --no-audit --no-fund --registry=https://registry.npmjs.org)
curl --proto '=https' -fsS --max-time 120 https://static.rust-lang.org/rustup/dist/x86_64-unknown-linux-gnu/rustup-init -o "$base/rustup-init"
printf '%s  %s\n' "$rustup_sha" "$base/rustup-init" | sha256sum -c
chmod 0700 "$base/rustup-init"
"$base/rustup-init" -y --no-modify-path --profile minimal --default-toolchain 1.101.0 --component rust-analyzer --component rust-src
rust="$RUSTUP_HOME/toolchains/1.101.0-x86_64-unknown-linux-gnu"
printf '%s  %s\n' eb43443b5f147fef5e9cf4ce98e3f79ae6ae0b50d5d185ac0077aad07b02bf91 "$rust/bin/rust-analyzer" | sha256sum -c
"$base/npm/node_modules/.bin/typescript-language-server" --version
"$base/npm/node_modules/.bin/scip-typescript" --version
"$rust/bin/rust-analyzer" --version
echo CPTR_PROVIDER_BUILD_PASS
