#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
export CARGO_TARGET_X86_64_UNKNOWN_FREEBSD_LINKER="$PWD/rust/beta/link-freebsd.sh"
export CARGO_TARGET_X86_64_UNKNOWN_FREEBSD_RUSTFLAGS="-Clinker-flavor=ld -Cstrip=symbols -Clink-arg=--sysroot=$FREEBSD_SYSROOT"
cargo build --manifest-path rust/freebsd/Cargo.toml --release --locked --target x86_64-unknown-freebsd
for name in observer worker; do
    exe=rust/freebsd/target/x86_64-unknown-freebsd/release/asqm-$name
    file "$exe"
    readelf -d "$exe" | grep NEEDED
done
