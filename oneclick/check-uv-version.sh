#!/usr/bin/env bash
# Exact version, with only the native GNU target suffix permitted.
set -euo pipefail
[[ $# == 1 ]] || exit 64
case "$(uname -m)" in
  x86_64|aarch64) arch="$(uname -m)" ;;
  *) exit 65 ;;
esac
[[ "$1" == 'uv 0.12.10' || "$1" == "uv 0.12.10 ($arch-unknown-linux-gnu)" ]] || exit 65
