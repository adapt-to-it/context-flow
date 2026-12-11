#!/bin/sh
# Equivalenza: a parità di corpo e di stato il fold Rust produce gli stessi byte del fold Python.
set -e
R="$(cd "$(dirname "$0")/../.." && pwd)"
. "$R/proxy-rs/prove/python.sh"
cargo build -q --manifest-path "$R/proxy-rs/Cargo.toml" --bin fold-driver
"$PY" "$R/proxy-rs/prove/equivalenza.py" "$@"
