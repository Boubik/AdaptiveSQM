# AdaptiveSQM 2.0 Beta for the FreeBSD 15.1 amd64 lab

[OPNsense test procedure in Czech](rust-beta-cs.md) · [Task status](TODO.md#20-beta-preparation) · [Security](security.md)

The separate lab archive selects a Rust controller for isolated regulation.
It retains the 1.22.0-rc13 Python supervisor, trusted broker, measurement and
recovery code, C readers and PHP interface. The UI and release marker keep
that version. Use BETA.json, the rc status banner and the worker digest to
distinguish builds. A normal Git checkout leaves Rust selection disabled.
No in-place upgrade, autostart, production release or RC40 migration.

## Migrated trials

The [Git manager and web procedure](beta-checkout-cs.md) covers an existing
isolated RC40 migration. Beta 2 Web updates the two Volt views when an
exact managed RC40 UI is present. The normal installer and the original
lab archive are separate. The existing app version remains 1.22.0-rc13.
Use the manager to identify the installed build and the pending candidate.

## Controller IPC

The verified entry point selects the packaged binary only after checking
the installed manifest and pinned digest. Before every launch the broker
reopens the root-owned, single-link 0755 regular file without following
links, checks its identity and digest, and passes that descriptor to an
isolated Python bootstrap. After dropping UID, GID and extra groups the
bootstrap verifies credentials, applies resource ceilings and executes
that descriptor with an empty environment. Startup depends on the trusted
system interpreter, loader and libraries. The binary enters Capsicum
before parsing configuration or reporting readiness. No Python fallback.

The anonymous Unix stream socket uses two-byte big-endian lengths and
bounded JSON frames of up to 512 bytes. Numeric reset parameters are
passed at launch. The worker receives neither a device nor a broker write
API. One proposal at a time, contiguous sequence and a matching verified
ACK are required. Clean EOF is accepted only between frames with no
pending proposal. Partial frames, invalid decisions and missing ACKs fail
closed. The diagnostic state hash grants no authority. The trusted broker
independently checks evidence, budgets and effective rates, journals,
writes and reads back before acknowledgement. A failed trial can leave
an unresolved receipt for operator review. Never delete it to force startup.

The shadow command compares fresh one-second observe telemetry against
the Python reference. It checks source continuity, rejects stale samples,
discards proposals and starts fresh sessions after proposals or epoch
resets. No ACKs or native transactions are available to this comparison.
The selection log identifies the requested build. Confirm a live process,
credentials, rights and current health separately.

## Native evidence and limits

A networkless QEMU guest running FreeBSD 15.1-RELEASE-p8 kernel and runtime
on amd64 with Python 3.11 passed the packaged smoke check at 86f9be8.
The kernel reported capability mode, fixture credentials, no controlling
terminal and just two constrained socket descriptors and stderr to /dev/null.
All 11 synthetic scenarios passed including gain, decrease, stop, faults,
rotation, rollback and lost quorum in both directions. The temporary root
transaction installed 64 files, verified an empty second plan, rejected
binary tampering and removed 63 files while retaining metadata.

This exercises the actual FreeBSD worker and virtual WAN. OPNsense configd,
GUI, account persistence, hardware timing, production measurement sources,
IPFW writes, outage recovery, reload and elapsed-time soak require the
[separate appliance procedure](rust-beta-cs.md). Trust the archive only
after comparing its SHA-256 through a trusted channel. Internal hashes
detect changes but do not authenticate the publisher.

## Build the lab archive

Use a clean Linux x86-64 checkout, locked dependencies and the Rust target
listed below. Extract the official FreeBSD 15.1-RELEASE amd64 base.txz
into an empty sysroot after verifying the distribution manifest. The test
build used SHA-256 `3768988b151c20f965679062b065c63a977d6bbb9f47fd83695ec2c40790c18f`
and rustc 1.101.0. Use a fresh target directory to avoid stale sysroot
objects. Keep output outside the checkout.

```sh
export CARGO_NET_OFFLINE=true
rust/freebsd/verify.sh &&
python3 -I -S -B rust/beta/accept.py &&
python3 -B rust/beta/test_lab.py &&
FREEBSD_SYSROOT=/path/to/sysroot rust/beta/cross.sh &&
python3 -B rust/beta/package.py /path/to/AdaptiveSQM-Beta.tar.gz
```

## Separate offline counter observer

The observer accepts synthetic copies of the schema 1 counter result from
[CounterReader.collect](../contrib/experimental/native_counter_source.py).
The [Rust child](../rust/freebsd/src/main.rs) measures byte deltas in a
separate process. The [parent](../rust/freebsd/observer.py) checks every
result and locally converts bytes over microseconds to Mbit/s. A test feeds
these values into the existing read-only Python/Rust policy comparison.

There is no installed adapter, interface lookup, live collection, controller
ACK, broker connection, shaper mutation or service configuration in this
path. The original C reader is compiled **only with ASQM_COUNTER_FIXTURE**
in the Linux test. Its synthetic libc records exercise the FreeBSD layout
contract including mismatched indexes, truncated records and 64-bit counters.
The parent never sends a name, address, path, credential or command.

## Reproduce

Use the development branch `feature/2.0-rust-beta` on unprivileged Linux,
with Python 3.12, cc, stable Rust, Clippy and rustfmt. Provision the Rust
target and locked crates once on the development machine. The checks
themselves need no external measurements or network services.

```sh
rustup target add x86_64-unknown-freebsd
cargo fetch --locked --manifest-path rust/freebsd/Cargo.toml
cargo fetch --locked --manifest-path rust/controller/Cargo.toml
CARGO_NET_OFFLINE=true rust/freebsd/verify.sh
python3 -B rust/check.py --long
python3 -B -m unittest discover -s tests -v
```

Local code revision [6775cb2](https://github.com/Boubik/AdaptiveSQM/commit/6775cb2918effeb30385ad81acac2fb35f8d1025)
builds on d4dbb86. Linux x86-64, Python 3.12.14 and rustc 1.101.0.
The [Beta workflow](../.github/workflows/rust-beta.yml) runs the adapter
checks and the existing long policy comparison separately.

| Check | Local result |
| --- | --- |
| Rust fmt, Clippy with warnings denied | Passed |
| Rust unit tests, debug and release | 3/3 in each build |
| Linux process and fixture tests | 9/9 passed |
| Counter projection into four-profile shadow replay | 56 traces, 664 comparisons, 109 discarded proposals, zero ACKs or mismatches |
| Separate 72-hour policy replay, seed 40 | 259,200 samples in 75 sessions, zero mismatches or rejections |
| Original Python regression suite | 1,774 run, zero failures, one disposable-root test skipped |
| FreeBSD x86-64 Cargo check, all targets | Passed type checking, including Capsicum calls |
| Native linking, kernel confinement and live sampling | Unrun |

The separate 72-hour replay exercises the policy and virtual worker. The
new observer exercises a full 3,600-snapshot session in the process tests.
Neither provides elapsed-time soak evidence on an appliance.

## IPC review

The trust boundary is an unprivileged development parent and a potentially
faulty observer. The parent controls the synthetic source, executable,
initial rates and session lifetime. Its checkout and build tools must be
trusted. Treat all responses as untrusted. A new process gets two anonymous
unidirectional pipes. There is one outstanding request. No listener or
filesystem socket is created. The random nonzero session identifier binds
replies to this run. It is visible to both endpoints and provides no
authentication. The parent compares all six response fields with an
independent calculation and returns only its own result.

Every frame starts with a big-endian unsigned 16-bit payload length. All
numeric fields below are unsigned and big-endian. The payload is fixed,
without strings other than the four literal version bytes.

| Direction | Payload bytes | Fields in order |
| --- | ---: | --- |
| Parent to child | 52 | SQB1, session u64, sequence u32, monotonic µs u64, ifindex u32, received and transmitted bytes u64 each, down and up kbit/s u32 each |
| Child to parent | 36 | SQD1, session u64, sequence u32, elapsed µs u32, received and transmitted delta bytes u64 each |

The first sample primes the interval. Its response has zero elapsed time
and zero deltas and produces no traffic measurement. Subsequent samples
require contiguous sequence, unchanged index and rates, monotonic counters
and 500,000–2,500,000 µs inclusive as in rc13 trusted measurements.
A regression or wrap discards the session. Unsigned checked subtraction
and widened multiplication enforce 100,000 Mbit/s per direction. The
observer requires observable rates from 1 to 2,000,000 kbit/s with whole
Mbit/s steps at and above 1 Gbit/s.

| Risk reviewed | Control and evidence |
| --- | --- |
| Confusion with the privileged channel | The existing broker accepts framed requests and independently authorizes, journals and verifies writes. This observer implements neither its request language nor its transaction methods. There is no forwarding path. |
| Partial frames, invalid lengths or stale replies | Fixed buffers and exact reads. The first invalid observation ends the session. Tests truncate each request prefix and alter each response field. |
| Replayed data or changed epoch | Session, sequence, timestamps, counter pair, interface index and rate pair are checked. Start a new process after a changed epoch. No automatic retry. |
| Stalls and resource growth | Nonblocking parent with a single one-second deadline across write, response header and body, including late arrivals. EOF, timeout or mismatch closes the pipes, kills and reaps the child. No unbounded history. |
| Inherited authority | The launcher refuses root and mixed real/effective/saved IDs, closes extra descriptors, clears the child environment, redirects stderr to the null device and caps CPU at 5 s, address space at 256 MiB and descriptors at 32. Core and regular-file output limits are zero. Tests inspect Linux descriptors with an explicitly inheritable file open. |
| Kernel isolation | On FreeBSD the child reduces stdin to read and stdout/stderr to write, enters Capsicum and checks capability mode before reading a frame. Any failure exits. The locked capsicum 0.4.5 dependency contains platform bindings. The adapter forbids unsafe Rust in its own code. |

### Observer residual risks and next gate

- Linux tests validate process separation and resource limits. They do
  not sandbox a hostile same-UID program. The local binary and interpreter
  are trusted development artifacts. Review dependency provenance, startup
  constructors, executable ownership, dedicated account and descriptor
  rights independently before any native trial.
- A matching delta cannot prove the identity, freshness or route binding
  of the original source. Index reuse with unchanged rates requires a
  trusted link-generation boundary. The future producer must bind the
  source, invalidate old epochs and independently enforce sample age.
- The one-second budget covers the exchange, excluding launch and cleanup.
  A live design must keep observation off the control loop and discard
  missed work. No automated restart or production recovery is included.
- A separately approved disposable FreeBSD VM must check native linking,
  capability entry failures, inherited rights, denial of additional device
  and network access, and child cleanup. Keep native broker recovery,
  journal interruption, writer isolation and rollback under separate gates.

## Monitoring a running migration trial

For the unmodified eba5b07 installation migrated by the 373eeea kit, keep
[monitor.py](../rust/beta/monitor.py) **outside** the existing verified
/root/asqm-migration/ASQM-switch directory. Verify its SHA-256 against
the reviewed commit before running it with isolated root Python.

```sh
/usr/local/bin/python3 -I -S -B /root/asqm-monitor.py
```

The check takes a minute plus publication waits. It reads local state and
process tables only. It never starts a service, creates another worker,
issues probes, acknowledges proposals or changes the shaper. It verifies
the kit and installed core, then requires fresh measurements and a stable
session. At both ends it checks the controller's parent, dedicated account,
Capsicum flag, descriptor set and rights. A process change, including
scheduled rotation, makes the comparison inconclusive. Retry on a stable
session. The kernel checks corroborate the running process, not executable
attestation. The result omits process identifiers and session tokens.

Read broker CPU (including reaped children) separately from the live Rust
child's ps time delta. The latter is rounded and can be null on unsupported
formats. RSS is an endpoint snapshot. A zero fast shaper count can mean
there was no qualifying load. Compare intervals under similar load and
distinguish active native measurements from fallback. A passing minute
cannot establish long-term stability or validate rate changes under load.

The development report now marks the first 60 seconds as a startup window
for average CPU and cadence only. A matching live health failure still
raises an alert immediately. Explicitly unrelated faults from another
version remain visible as historical evidence. This change does not
replace the frozen reporter inside an existing migration kit.
