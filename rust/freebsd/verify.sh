#!/bin/sh
set -eu
if [ "$(uname -s)" != Linux ] || [ "$(id -u)" -eq 0 ]; then
    echo "Use an unprivileged Linux development checkout only." >&2
    exit 1
fi
cd "$(dirname "$0")"
cargo fmt --all -- --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo test --locked --release
cargo check --locked --target x86_64-unknown-freebsd --all-targets
cargo build --locked --release
cargo build --locked --manifest-path ../controller/Cargo.toml --release
python3 -B test_observer.py
