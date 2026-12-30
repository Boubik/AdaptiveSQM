#!/bin/sh
set -eu
if [ "$(uname -s)" != Linux ]; then
    echo "Offline Linux development check only. Do not run on the firewall." >&2
    exit 1
fi
if ! command -v cargo >/dev/null 2>&1; then
    echo "Cargo is required on the Linux development host. See docs/rust-alpha.md." >&2
    exit 1
fi
cd "$(dirname "$0")/.."
manifest=rust/controller/Cargo.toml
cargo fmt --manifest-path "$manifest" --all -- --check
cargo clippy --locked --manifest-path "$manifest" --all-targets -- -D warnings
cargo test --locked --manifest-path "$manifest"
cargo test --locked --manifest-path "$manifest" --release
cargo build --locked --manifest-path "$manifest" --release --bins --examples
python3 -B rust/shadow.py
python3 -B rust/check.py --long
python3 -B rust/bench.py
python3 -B scripts/replay_controller.py --scenario all
python3 -B -m unittest discover -s tests -p 'test_controller*.py' -v
python3 -B -m unittest discover -s tests -v
