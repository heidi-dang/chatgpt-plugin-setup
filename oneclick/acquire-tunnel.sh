#!/usr/bin/env bash
set -euo pipefail
[[ $# == 1 ]] || { echo 'Usage: acquire-tunnel.sh NEW_ARCHIVE_PATH' >&2; exit 64; }
case "$(uname -m)" in
 x86_64) arch=amd64; digest=efec9415c4a565f569d93cb535782428bf53d0ec9566afbb80a352e8525c192f;;
 aarch64) arch=arm64; digest=eb2613d8d6dbcfdb6ed1babf9e7cedb031a4294e9ebddeead74b59621a06787a;;
 *) exit 69;;
esac
[[ ! -e "$1" && ! -L "$1" ]] || exit 73
umask 077
tmp="$(mktemp)"
trap 'rm -f -- "$tmp"' EXIT
url="https://github.com/openai/tunnel-client/releases/download/v0.0.23/tunnel-client-v0.0.23-linux-$arch.zip"
curl --proto '=https' --proto-redir '=https' --fail --silent --show-error --location --max-time 300 --output "$tmp" "$url"
actual="$(sha256sum -- "$tmp")"
[[ "${actual%% *}" == "$digest" ]] || { echo 'Official release digest mismatch' >&2; exit 65; }
(set -o noclobber; cat "$tmp" > "$1")
echo 'Pinned OpenAI release archive verified against recorded GitHub asset digest.'
