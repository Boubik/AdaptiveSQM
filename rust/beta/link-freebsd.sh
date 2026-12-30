#!/bin/sh
# rustc invokes this as a GNU-flavour direct linker, not as a C compiler.
set -eu
sysroot=${FREEBSD_SYSROOT:?set FREEBSD_SYSROOT to extracted amd64 base}
lib="$sysroot/usr/lib"
lld="$(rustc --print sysroot)/lib/rustlib/x86_64-unknown-linux-gnu/bin/rust-lld"
exec "$lld" -flavor gnu --sysroot="$sysroot" -m elf_x86_64_fbsd \
    -pie -z relro -z now -z noexecstack --as-needed \
    --dynamic-linker=/libexec/ld-elf.so.1 -L"$lib" -L"$sysroot/lib" \
    "$lib/Scrt1.o" "$lib/crti.o" "$lib/crtbeginS.o" "$@" \
    -lc -lgcc_s "$lib/crtendS.o" "$lib/crtn.o"
