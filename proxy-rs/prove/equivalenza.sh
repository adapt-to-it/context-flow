#!/bin/sh
# Equivalenza: a parità di corpo e di stato il fold Rust produce gli stessi byte del fold Python.
set -e
R="$(cd "$(dirname "$0")/../.." && pwd)"
cargo build -q --manifest-path "$R/proxy-rs/Cargo.toml" --bin fold-driver
python3 "$R/proxy-rs/prove/equivalenza.py" "$@"
