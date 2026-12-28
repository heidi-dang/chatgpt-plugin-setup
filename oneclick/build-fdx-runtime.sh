#!/usr/bin/env bash
set -euo pipefail
# Compile the exact compatible FDX source as a non-root operator. Neither Rust
# nor the build output is installed globally or executed as root.
[[ $# == 1 && "$(id -u)" != 0 ]] || exit 77
base="$(realpath -e -- "$1")"
[[ ! -L "$1" && "$(stat -c '%u:%a' "$base")" == "$(id -u):700" ]] || exit 65
[[ "$(uname -m)" == x86_64 ]] || { echo 'FDX native pin is linux x86_64' >&2; exit 65; }
umask 077
source_sha=72badcd42b6e1bf3932f1f773e512d6c52c1b47e
lock_sha=fc04189b4eb0deb60bbabca19b61df568cc7383501c46a831013d29ad02b1607
rust_version=1.101.0
patch_sha=0c6426635970e165021cc135f2fd825e24b38c5445c65397d71a93e01237e8e2
source_tree=c5beb09e5dd1eea1f85090cd3a308c41e1ed1f0e
rustup_sha=dd881cd289f588cae10e098b675fe77e2dc66cba7246a2ef2381f33a0f363c13
for name in cargo-home rustup-home src target rustup-init provenance.json; do [[ ! -e "$base/$name" && ! -L "$base/$name" ]] || exit 73; done
mkdir -m700 "$base/cargo-home" "$base/rustup-home" "$base/src"
export CARGO_HOME="$base/cargo-home" RUSTUP_HOME="$base/rustup-home" CARGO_TARGET_DIR="$base/target" CARGO_BUILD_JOBS=4
curl -fsS --proto '=https' --max-time 120 https://static.rust-lang.org/rustup/dist/x86_64-unknown-linux-gnu/rustup-init -o "$base/rustup-init"
printf '%s  %s\n' "$rustup_sha" "$base/rustup-init" | sha256sum -c
chmod 0700 "$base/rustup-init"
"$base/rustup-init" -y --no-modify-path --profile minimal --default-toolchain "$rust_version"
export PATH="$CARGO_HOME/bin:/usr/bin:/bin"
[[ "$(rustc --version)" == "rustc $rust_version "* ]] || exit 65
git -C "$base/src" init -q
git -C "$base/src" fetch --depth=1 https://github.com/heidi-dang/FlowDeck.git "$source_sha"
git -C "$base/src" checkout --detach FETCH_HEAD
[[ "$(git -C "$base/src" rev-parse HEAD)" == "$source_sha" ]] || exit 65
printf '%s  %s\n' "$lock_sha" "$base/src/Cargo.lock" | sha256sum -c
printf '%s  %s\n' "$patch_sha" "$base/fdx-dependency-resolution.patch" | sha256sum -c
git -C "$base/src" apply --index "$base/fdx-dependency-resolution.patch"
[[ "$(git -C "$base/src" write-tree)" == "$source_tree" ]] || exit 65
(cd "$base/src" && cargo build --locked --release -p fdx --bin fdx)
binary="$base/target/release/fdx"
[[ -f "$binary" && -x "$binary" && ! -L "$binary" ]] || exit 65
"$binary" capabilities --contract-version 1 --format json | /usr/bin/python3 -I -c 'import json,sys; c=json.load(sys.stdin); assert c["fdx_protocol_version"]==2 and c["capability_contract_version"]==1'
/usr/bin/python3 -I - "$base" "$binary" "$source_sha" "$lock_sha" "$rust_version" "$patch_sha" "$source_tree" <<'PY'
import sys,pathlib,hashlib,json,os
base,binary=map(pathlib.Path,sys.argv[1:3])
source,lock,rust,patch,tree=sys.argv[3:]
pin={"source":source,"cargo_lock":lock,"rust":rust,"patch":patch,"source_tree":tree,"sha256":hashlib.sha256(binary.read_bytes()).hexdigest(),"size":binary.stat().st_size}
with (base/"provenance.json").open("x") as f:json.dump(pin,f,sort_keys=True);f.flush();os.fsync(f.fileno())
fd=os.open(base,os.O_DIRECTORY);os.fsync(fd);os.close(fd)
PY
echo "Pinned native FDX built; protocol 2 capability contract verified."
