# First-run setup and native GUI design

Includes experimental native model staging in 1.3.0; 1.4.0 adds guarded persistent activation, finalization and explicit disabling; automatic live reload, rollback and GUI remain planned. The inventory and setup commands introduced in 1.1.0 are read-only.

## Inventory

```sh
service adaptive_sqm inventory
```

The JSON schema exposes live rule numbers, queue IDs, scheduler IDs, rates, matching rule comments and rule UUID hints. State is `ready`, `setup_required`, `review_required` or `unavailable`. A ready result means the existing named pair passed runtime snapshot and probe-route interface checks, not that a persistent configuration is owned or that Internet connectivity is established. Non-ready returns exit status 1. A missing live shaper can be temporary, so never infer an empty persistent configuration from this result.

## Persistent setup preview (1.1.0+)

```sh
service adaptive_sqm setup
```

Or from a 1.1.0+ source checkout, without updating the installed service:

```sh
python3 adaptive_sqm.py --setup-plan
```

Reads the local `/conf/config.xml` TrafficShaper model without writing it or exporting the complete configuration. Corroborates the rule UUID and logical interface comment against the live inventory, resolves rule target → queue UUID → pipe UUID, and checks numeric IDs, enabled state, scheduler, mask, restrictions and extra references. The verified live pair must still use the existing dedicated queue names. This is a diagnostic snapshot, not persistent ownership, a lock against concurrent GUI edits, or proof of all possible PF/IPFW consumers.

A creation preview is possible only if both the explicit persistent model and live inventory are empty. It reports the proposed counts (two of each object) and required safe initial rates; it does not provision anything. Missing/unrecognized model, partial or conflicting state requires review. No config or service changes are made. Non-ready returns exit status 1. Native testing is still pending.

## Explicit rule selection (1.2.0+)

The setup preview lists enabled persistent rules with their UUID, direction, logical interface and description as candidates, not compatibility verdicts. The operator can preview an arbitrary pair without requiring the dedicated queue names:

```sh
python3 adaptive_sqm.py --setup-plan --down-rule-uuid DOWN_UUID --up-rule-uuid UP_UUID
```

Replace both placeholders with actual rule UUIDs. The preview validates runtime mapping and persistent relationships and rejects overlapping or unclassifiable live shaper rules on the selected WAN. Preview itself does not save the selection, change the service, or authorize the writer to use the pair. To opt in, save the verified UUID binding explicitly as described below. The existing default named-pair controller remains compatible, with stricter exclusive scheduler-child verification. Native PPPoE inventory and the default persistent setup preview have passed on 1.1.0; arbitrary-pair selection remains offline-tested.

## Save a verified existing pair (1.2.0+)

Optional: existing installations without a saved binding continue using the dedicated queue names. Review setup candidates and verify both UUIDs first:

```sh
service adaptive_sqm setup
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --setup-plan --down-rule-uuid DOWN_UUID --up-rule-uuid UP_UUID
```

Only with independent console access, after checking the preview and stopping the service and all foreground trials:

```sh
service adaptive_sqm stop
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --bind-existing --down-rule-uuid DOWN_UUID --up-rule-uuid UP_UUID
service adaptive_sqm setup
service adaptive_sqm doctor
```

After the checks pass, start the service explicitly. Binding changes never start it automatically.

```sh
service adaptive_sqm start
service adaptive_sqm status
```

The binding file at `/var/db/adaptive_sqm/binding.json` stores the six UUIDs and logical interface, not numeric runtime IDs. The worker checks persistent relationships and exclusive live shaper mapping on every snapshot; the supervisor pins the binding identity, and the recovery journal and cache identity are tied to it. A changed, malformed or inaccessible binding fails closed. Stop the service before changing selection; an unresolved journal blocks the operation. To return to the named-pair policy, stop the service and explicitly run `python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --clear-binding`, then verify the named pair before starting. Do not manually delete or edit the binding or journal to bypass a fault.

This opt-in path has offline tests but still needs native validation. It cannot establish ownership of every possible PF consumer, prevent all concurrent OPNsense configuration changes, or make IPFW verification and writes atomic. Automatic shaper creation and trusted reload integration remain planned.

## Create a new dedicated shaper (experimental, 1.3.0+)

On a fresh installation, setup checks must pass before the installer enables the service. Without a verified pair, installation completes with service and autostart disabled. Existing installations keep their prior mode and settings.

Do not use creation on an appliance with an existing shaper. It requires a verifiably empty live IPFW/dummynet shaper, an empty or absent persistent TrafficShaper model, no detected legacy/PF shaping references, and direct agreement between the enabled logical interface and all three probe routes. Unsupported mappings, models or ambiguous output are refused. Native validation of creation is still pending; use an isolated OPNsense test VM with console access.

First preview the exact six disabled objects. The rates below are examples, not automatically measured capacity:

```sh
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --create-plan --logical-interface wan --initial-down 100 --initial-up 20
```

If the preview is correct, stop the service and any trials, and explicitly confirm the token from the preview:

```sh
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --stage-shaper --logical-interface wan --initial-down 100 --initial-up 20 --confirm-plan TOKEN_FROM_PREVIEW
```

The root-only wrapper holds the supervisor and writer locks, rejects a saved binding or unresolved journal, rechecks the complete plan, and records a private pending receipt before invoking the OPNsense PHP model adapter. The adapter checks its supported model version and configuration hash under the native configuration lock, allocates IDs through the model, validates all objects, and saves with native configuration history. It stages two disabled pipes, queues and rules, using symbolic references in the preview and actual UUID relationships in the saved model. It does not call reconfigure, start the service, or write runtime bandwidth. The wrapper verifies disabled objects and relationships after saving and records their UUIDs in `/var/db/adaptive_sqm/setup-receipt.json`. A pending or existing receipt blocks a second creation attempt. Never assume a timeout implies no change.

Inspect the objects in Firewall → Shaper in the OPNsense GUI. Manual activation, applying changes, verifying runtime mapping and enabling observe mode are separate administrator actions. Automatic activation, cancellation/rollback of staged objects, and durable ownership recovery from a pending receipt are not implemented. If staging fails, inspect the receipt, GUI and native configuration history; do not delete unrelated objects or blindly retry. Native save and reload are not an atomic transaction.

Once activation has been independently verified, use the existing setup and doctor commands and enable observe mode before active regulation. On a previously unprepared install, explicitly set `adaptive_sqm_enable=YES` and `adaptive_sqm_active=NO` using sysrc before starting the service. Existing installations do not need to stage anything.

## Activate and finalize a staged pair (1.4.0+; test VM only)

The staged receipt now records a fingerprint of the full TrafficShaper model. Receipts from 1.3.0 without that fingerprint cannot be automatically activated. Do not reconstruct or edit a receipt to bypass checks. Existing configurations without a setup receipt are unaffected.

Use the installed controller at `/usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py`. Keep the service and foreground trials stopped; use independent console access. First inspect and preview:

```sh
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --setup-status
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --activation-plan
```

If the model and empty runtime are verified, copy the activation confirmation token:

```sh
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --enable-staged --confirm-plan TOKEN_FROM_PREVIEW
```

This enables only the six staged persistent objects via the native model, checks the model fingerprint again, and records `enabled_pending_apply`. It does **not** reload IPFW. Apply the shaper configuration in the OPNsense GUI, inspect the result, then run:

```sh
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --finalize-setup
service adaptive_sqm setup
service adaptive_sqm doctor
```

Finalization checks the full model and live UUID mapping, refuses ambiguous or changed objects and saves the verified binding. Repeating finalization rechecks the configuration. No service is started automatically. Enable observe-only service explicitly as documented above. Active startup is blocked if a setup receipt exists but is not finalized with its matching binding.

Before finalization, an explicit rollback preview and confirmation can disable the same unchanged six objects:

```sh
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --rollback-plan
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --disable-staged --confirm-plan TOKEN_FROM_PREVIEW
```

Manually apply the disabled configuration in the GUI and verify runtime state. No objects are deleted and no unrelated configuration is restored. If the receipt is pending, activating or rollback_required, a model write may have completed despite an error. Inspect GUI and configuration history; automatic recovery of uncertain outcomes, deletion/cancellation, and automatic live reload/rollback remain unimplemented. A rolled_back receipt does not prove the live configuration has been reapplied. These features have offline tests only.

## Setup workflow (planned)

1. Inspect persistent TrafficShaper model and current live IPFW inventory. Distinguish disabled, missing, partially configured, conflicting and ready states.
2. Choose the WAN and an existing compatible pair, or create a dedicated pair. Automatic selection requires unambiguous identity and exclusive use; never adopt unrelated rules silently.
3. Store persistent pipe, queue and rule UUIDs, not runtime numeric IDs. Verify their mapping, including after a reload. UUID hints in runtime comments alone do not prove ownership.
4. Obtain safe starting download and upload bandwidth from the administrator. Do not derive capacity from idle traffic. Preview all planned changes, including rule ordering and affected interfaces.
5. Require explicit approval before creating or changing persistent objects. Stop the active service and resolve any journal before applying. Use validated TrafficShaper model/API methods, create only necessary owned objects, maintain a backup and record created UUIDs.
6. Apply via the supported OPNsense service mechanism. Verify the resulting runtime mapping and route. If a step fails, stop and roll back only verified owned changes, never overwrite concurrent administrator edits.
7. Start in observe mode on a new appliance; enable active mode after validation. The GUI must show missing setup, conflict, waiting WAN, observing, active and fault states distinctly.

## Integration

Use one validated setup backend for CLI and GUI. OPNsense MVC model stores plugin configuration; configd actions expose bounded, validated service actions with ACLs. Do not add a custom WAN listener, persist administrative API credentials, or directly rewrite config.xml. Package as os-adaptive-sqm, with native configuration backup and upgrade handling, and pursue review in the OPNsense plugins repository once integration tests are complete.

References:
- [Trafficshaper API](https://docs.opnsense.org/development/api/core/trafficshaper.html)
- [configd](https://docs.opnsense.org/development/backend/configd.html)
- [OPNsense development workflow](https://docs.opnsense.org/development/workflow.html)

## Interrupted activation/disable reconciliation (development)

If an existing staging receipt is stuck in `activating` or `rollback_required`, stop AdaptiveSQM and foreground trials, retain the receipt, and inspect the current persistent and live shaper. With independent console access, the operator can use the existing root CLI with the same WAN/target settings as the original setup:

```sh
/usr/local/bin/python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --reconcile-setup
``

This action only updates the local setup receipt after verifying its complete saved model fingerprint, UUID relationships, enabled/disabled flags, WAN identity, absence of an existing binding, and either verified empty runtime or a verified enabled live pair. It checks that the config XML has not changed during reconciliation. It never repeats the native toggle, creates or deletes objects, reloads IPFW, or starts a service. An interrupted enable that did not occur returns to staged; if the persistent model was enabled it returns to enabled_pending_apply. An interrupted disable that did not occur returns to enabled_pending_apply; a verified disabled model with empty runtime becomes rolled_back. A disabled model with live objects still requires manual native apply/review. The earlier pending creation state without a verified UUID fingerprint is deliberately not recovered automatically. Finalization still requires the existing live verification. This is operator setup recovery, not a required upgrade migration.

## Cancel a provably unchanged interrupted creation (development)

When staging was interrupted and the receipt remains `pending`, an operator can preview cancellation with `adaptive_sqm.py --cancel-setup-plan` (using the same configured WAN and targets). The command checks the original exact config SHA-256, the original disabled-object creation token and current verified empty runtime. No binding may exist. Only after a successful preview, call `adaptive_sqm.py --cancel-pending-setup --confirm-plan TOKEN` with the returned **cancellation** token. The root-only action requires the default state directory, stopped supervisor and foreground trials, no pending recovery/reload/installer transaction, and repeats the live/config/receipt checks before removing the pending receipt. It does not delete a single native shaper object, reload IPFW or start a service. If any native configuration was modified, including a successful but unacknowledged stage, retain the receipt for manual review. This deliberately does not solve recovery of uncertain created objects. A fresh creation preview is required before another staging attempt.
