#!/bin/sh
# Prova di servizio del fold Python (proxy/prova_servizio_fold.py) eseguita sul fold Rust, tramite proxy/fold_rs.py.
set -e
R="$(cd "$(dirname "$0")/../.." && pwd)"
. "$R/proxy-rs/prove/python.sh"
cargo build -q --manifest-path "$R/proxy-rs/Cargo.toml" --bin fold-driver
CF_FOLD_RS=1 "$PY" "$R/proxy/prova_servizio_fold.py"
