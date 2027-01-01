# FreeBSD 15.1 amd64 lab archive

This is the separate offline-tested OPNsense lab build from eba5b074e13f887158b8c95875e56e8f52faa4ca.
Verify SHA-256 against the independently supplied digest before extracting.
Use a fresh private directory under /root on a disposable test machine.
Follow the [Czech lab guide](../../../docs/rust-beta-cs.md) starting with
`sh rust/beta/smoke.sh`. Keep existing installations untouched.

The directory is excluded from Git exports so later builds cannot embed this archive.

For an existing, matching **isolated 1.21.0-rc40** installation use
`ASQM-switch.tar.gz` and the [stopped migration and rollback guide](../migration/README.md).
The fresh lab installer intentionally refuses in-place replacement.

For a migrated installation use [beta.sh](../../../docs/beta-checkout-cs.md).
Beta2.tar.gz is the earlier ff89168 build.

Beta2-web.tar.gz (37fff80) is the earlier read-only web build.
Beta2-editor.tar.gz (95bf6df) is the current managed candidate. Keep all
older archives for identification and rollback. Use the manager to apply
the update in a maintenance window. Never unpack it onto the live tree.

[Beta 3 lab](../../../docs/beta3-lab-cs.md) is a separate offline test archive.
Its disposable test signature does not establish a production release identity.
The default apply command still selects Beta 2 Editor. Only the explicit
[stopped lab switch](../../../docs/beta2-to-beta3-cs.md) selects Beta 3.
Never unpack the archive over an installed service.

[Beta 4 lab](../../../docs/beta3-to-beta4-cs.md) uses a separate disposable
lab key. Only the explicit stopped switch from Beta 3 selects it.
Keep both archives for verified rollback and interrupted recovery.

[Beta 5 lab](../../../docs/beta4-to-beta5-cs.md) is signed with a disposable
Ed25519 lab key. Verify the manager checkout independently. Use `./beta.sh plan5`
to inspect the direction. Only `beta5` and `back4` switch the stopped pair.
Keep the older kits and the original RC40 backup.

[Beta 6 lab](../../../docs/beta6-lab-cs.md) supports the explicit stopped
[5 ↔ 6 switch with verified backups](../../../docs/beta5-to-beta6-cs.md).
Use selftest6 for the disposable switch suite and test6 for FreeBSD acceptance.

[Beta 8](../../../docs/beta7-to-beta8-cs.md) remains the managed 7 ↔ 8 pair.
[Beta 9](../../../docs/beta9-lab-cs.md) supports the stopped
[8 ↔ 9 switch with verified backups](../../../docs/beta8-to-beta9-cs.md).
Use `./beta.sh selftest9` for disposable switch tests or `./beta.sh test9`
on FreeBSD to include the signed worker and staged round trip.

[Beta 10](../../../docs/beta10-lab-cs.md) supports the explicit stopped
[9 ↔ 10 switch with verified backups](../../../docs/beta9-to-beta10-cs.md).
Use `./beta.sh selftest10` for switch simulations or `./beta.sh test10`
on FreeBSD to include the signed worker and staged round trip.

[Beta 11](../../../docs/beta11-lab-cs.md) supports the [stopped 10 ↔ 11 switch](../../../docs/beta10-to-beta11-cs.md). Use
`./beta.sh selftest11` for signed simulations or `./beta.sh test11` on
FreeBSD for worker checks and a disposable 10 → 11 → 10 → 11 rehearsal.
The active Beta 10 installation and RC40 backup are outside this rehearsal.

[Beta 12](../../../docs/beta12-recovery-cs.md) checks the broker rate epoch before native opening reads. Use plan12, test12 and a verified stopped backup before beta12.

[Beta 13](../../../docs/beta13-lab-cs.md) supports the [stopped 12 ↔ 13 switch](../../../docs/beta12-to-beta13-cs.md).
Use plan13, test13 and a verified stopped backup. Resolve pending recovery first.

Beta 14 [stopped switch and recovery](../../../docs/beta13-to-beta14-cs.md). See [lab checks](../../../docs/beta14-lab-cs.md).

Beta 15 [stopped switch and recovery](../../../docs/beta14-to-beta15-cs.md). See [lab checks and repeated cost comparison](../../../docs/beta15-lab-cs.md).

Beta 16 offline candidate only. See [lab checks and comparison](../../../docs/beta16-lab-cs.md).
