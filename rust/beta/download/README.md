# FreeBSD 15.1 amd64 lab archive

This is the separate offline-tested OPNsense lab build from eba5b074e13f887158b8c95875e56e8f52faa4ca.
Verify SHA-256 against the independently supplied digest before extracting.
Use a fresh private directory under /root on a disposable test machine.
Follow the [Czech lab guide](../../../docs/rust-beta-cs.md) starting with
`sh rust/beta/smoke.sh`. Keep existing installations untouched.

The directory is excluded from Git exports so later builds cannot embed this archive.
