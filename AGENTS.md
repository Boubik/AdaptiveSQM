# Working on AdaptiveSQM

Read [CONTRIBUTING.md](CONTRIBUTING.md), the [current tasks](docs/TODO.md#current-work)
and the [security model](docs/security.md). Check the branch, working tree and
release marker before editing. Preserve unrelated work. Keep development away
from the appliance checkout used by an active trial.

## For the 2.0 Rust Alpha task

- Follow [docs/rust-alpha.md](docs/rust-alpha.md) on `feature/2.0-rust-alpha`.
  The Alpha deliverable is an offline controller, differential tests and a
  reproducible evaluation. Keep Python as the reference. Do not deploy Alpha.
- For an end-to-end Alpha request, resume at the first incomplete A1–A5 item
  in [docs/TODO.md](docs/TODO.md#20-alpha-development). Verify previous results
  against the checkout. Complete the next independent task after each test
  run. A milestone, commit or progress update is not a reason to wait for input.
- At each milestone, update the checklist with evidence. Keep a short handoff
  in the Alpha plan with the tested revision, commands, results, unresolved
  differences and next step. If blocked, record the exact problem and continue
  independent work. Preserve partial progress for the next run.
- Keep commits focused. When asked to push, use only the assigned development
  branch and fast-forward updates. Stop at the Alpha report. Leave integration,
  release, merge and appliance work for a separate decision.

## Safety and verification

Use synthetic or sanitized fixtures. Never commit raw firewall configuration,
addresses from private logs, credentials, recovery state or captures. Keep
privileged operations behind the existing broker. Do not turn diagnostics,
replay, proposals or stale evidence into write authorization.

Use the [offline development checks](docs/development.md#development) and
relevant focused tests. Distinguish passed, failed and unrun checks. Report
the branch and commit, changed behavior, measured limits and remaining risks.
Offline success does not establish native safety or authorize a release.
