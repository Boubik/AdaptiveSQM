# First-run setup and native GUI design

This is a design for future provisioning, not an implemented write path. The inventory and setup commands introduced in 1.1.0 are read-only.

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
