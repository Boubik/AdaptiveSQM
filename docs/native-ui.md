# Native overview and management (1.10.0+)

This is an experimental integration, not an official OPNsense package. Normal `sh install.sh` installs and updates the overview automatically. Open **Services → AdaptiveSQM → Overview**, or the existing URL `/ui/adaptivesqm`.

The authenticated GET API `/api/adaptivesqm/overview/get` invokes a fixed read-only configd action. It returns selected measurements, not configuration XML, raw logs, journals, probe IPs or PIDs. Overview remains read-only. The separate Settings page has its own management privilege; no new network listener is introduced. The privilege label is now **Services: AdaptiveSQM Overview**; its existing ACL identifier remains unchanged.

## Install and upgrade

```sh
sh install.sh
```

The installer checks UI files before stopping the controller. It migrates exact 1.7.0 files and tracks SHA-256 hashes of managed files. Locally modified or unrelated files are refused before deployment. In the development installer, core files, owned UI files, manifest and installed-version metadata are replaced together under a durable recovery receipt. Interrupted file replacement is recovered on the next installer run if identities are still verified. This is not a complete native service transaction: configd activation happens after the files commit and after restoring the previous service state when known. Inspect activation errors and retry the installer; a manifest-bound activation receipt forces a new configd restart/probe until successful, even on a same-version install. No automatic rollback of a running controller.

Configd is restarted after a file upgrade or when the action check fails. The shared menu/ACL caches are invalidated. To defer configd activation on a remote appliance:

```sh
sh install.sh --defer-configd
```

With independent console access, complete activation using `service configd restart` and `configctl adaptivesqm overview`. Do not restart configd during other configuration operations. To skip GUI deployment altogether, use `sh install.sh --no-ui`; this does not remove an existing UI. Install-only mode copies UI files but defers configd activation. Since 1.9.1 the separate UI installer is removed. Re-run `sh install.sh` from the matching version to repair missing managed GUI files; the combined transaction may stop and restart the controller when files need repair.

## Verification

```sh
service adaptive_sqm status
configctl adaptivesqm overview
```

Version 1.7.0 native CLI, configd and administrator GUI rendering were verified on an existing PPPoE installation. Native upgrades through 1.9.0 installed and rendered the GUI automatically. Test a dedicated non-admin account with and without the overview privilege; deny access to both page and API without the privilege. Native ACL enforcement remains unverified. Never expose the management UI publicly.

Since 1.9.0 the overview supports automatic refresh on/off, intervals of 5, 10, 15, 30, 60 or 120 seconds, and a manual Refresh button. Defaults are enabled and 15 seconds. Browser-local preferences are retained on reload; no firewall setting is changed. Measurements are still published approximately every 10 seconds, with history approximately once per minute. Paused values are explicitly labeled last-observed; no overlapping requests are scheduled. The history range selector shows the last 15, 60 or 120 minutes within the latest 120 stored rows. Graphs show download/upload traffic and limits, excess RTT/P90, and worker CPU since startup. Diagnostic values include IPFW calls/s, worker elapsed time, samples, missed quorum, writes and observed loaded throughput. Older history without latency windows leaves gaps. Missing samples remain gaps. History does not establish current availability.

If the menu is absent but the page opens directly, inspect `grep -n AdaptiveSQM /usr/local/opnsense/mvc/app/models/OPNsense/AdaptiveSQM/Menu/Menu.xml /var/lib/php/tmp/opnsense_menu_cache.xml` and log out/in or reload the browser. The Services menu structure follows native OPNsense examples. Current MVC configuration uses `/var/lib/php/tmp` (upstream `mvc/app/config/config.php`), rather than the old `/tmp`. Version 1.9.1 invalidates the two named cache files at both locations. If needed, delete only these two caches and refresh the browser. Do not widen ACLs to work around a missing menu. Native menu visibility was confirmed after invalidating the MVC tempDir caches on 1.9.0.

To remove the preview, inspect the exact paths in deploy_ui.py and remove only AdaptiveSQM-owned files, not shared directories. Restart configd and invalidate the named menu/ACL caches in /var/lib/php/tmp and /tmp with console access. A native package lifecycle remains planned.

References: [OPNsense configd](https://docs.opnsense.org/development/backend/configd.html), [module example](https://docs.opnsense.org/development/examples/helloworld.html).


## Settings and service management (experimental, 1.10.0+)

Open **Services → AdaptiveSQM → Settings**. The separate privilege **Services: AdaptiveSQM Management** permits access to this page and the fixed GET/POST management endpoints. Monitoring-only accounts must not be granted it. Verify permissions on a test appliance; ACL definitions are tested offline, not yet native non-admin enforcement.

The settings page uses standard OPNsense selectpicker and table-form components. It reads the existing rc.conf.d/adaptive_sqm fragment; there is no second configuration source, and no native persistent MVC settings model yet. Only plain, root-owned rc assignments are supported. Custom shell syntax or duplicate assignments are refused rather than evaluated by the editor. Preserve settings outside the supported form using the CLI. Overrides elsewhere in the rc configuration system are not managed by this form.

The form supports autostart, active/observe mode, profile, runtime WAN name or auto, three distinct IPv4 probe targets, passive shaper snapshot interval (1–5 seconds), and automatic or explicit minimum rates and optional maximum rates in Mbit/s.

Use independent console access to test the management path. When stopped, Apply saves settings; start remains a separate action. When running, Apply & Restart requires explicit confirmation and uses the existing guarded stop/save/start operation. Unresolved recovery, uncertain service state or a pending reload blocks the relevant operation. An incomplete or malformed settings response clears the previous revision and disables mutations until a valid refresh. The two maximum-rate information controls expand independently in a fixed-column form; opening either is local and does not issue API requests. Verify actual layout in the native theme at desktop and narrow viewport widths. Save requires the service stopped, no unresolved recovery journal, supervisor and foreground writer locks, and an unchanged SHA-256 revision of the file. The stopped-only save atomically replaces the rc fragment without starting the service. There is no automatic configd-triggered shaper reload, rollback of runtime rates, or migration of old journals. Start checks doctor and finalized setup first; successful start means requested, not worker readiness. Stop and restart use the native rc service; restart does not start again if stop or recovery is uncertain. A timeout may leave an operation partly completed, so inspect service status before retrying. Do not run CLI service/configuration commands concurrently with the GUI.

Native verification of the new management API, GUI controls and service transitions is still required. Test with both an administrator and a monitoring-only account, including direct API access denial. Do not stop or restart a production firewall service remotely solely to test a UI.



## Diagnostics and event log (1.11.0+)

The independent **Services: AdaptiveSQM Diagnostics** privilege grants read-only Diagnostics and Log File pages. Doctor and Setup invoke the existing CLI preflight and preview with configured settings. They return selected statuses, not UUIDs, configuration XML, journal contents or raw errors. Recovery journal presence during active operation is normal. No configuration or rate change is performed.

Log File shows the latest 200 recognized structured events within the last 512 KiB of the current service log. Use the category picker, local text search and pagination. The default Important events view retains explicit supervisor stop requests and faulted supervisor completion; Faults / warnings includes faulted completion but not a clean stop. Worker / calibration retains both. A recorded stop request does not identify the signal sender. Rotated logs and periodic measurement rows are not included. A missing event is not proof that no event occurred. Raw error text, addresses and IDs remain CLI-only. The underlying log retention is unchanged. Diagnostics clears previous check results during a new request; absent journal evidence is Unknown, not Not present.

Settings uses the native page-header service control slot with the existing guarded management API, confirmation prompts and result messages. This is not yet registration with OPNsense's system-wide service list or dashboard widget. The outer page panel no longer floats; verify footer behavior on the actual theme. All new native pages and ACL behavior require appliance testing.


## Peak-preserving graphs (1.12.0+)

New history windows display the arithmetic mean and peak traffic, last verified bandwidth limit, transient minimum/maximum limits when different from the last limit, and maximum raw excess RTT. Older records show their original snapshot only. The live summary cards still display the latest published measurement. A completed history window can appear only after the next periodic history publication; refreshing the browser does not force a measurement or close a window. Existing history and settings are preserved.


## Longer history (1.13.0+)

The range selector includes 24 hours (15-minute summaries), 7 days and 30 days (hourly summaries). Existing 15-minute, 1-hour and 2-hour views retain minute windows. Longer ranges use fixed read-only configd actions via the existing overview ACL; no new management permissions. The selected range is saved locally. To limit archive read overhead, automatic refresh is at least 60 seconds in long-range views; manual refresh and switching ranges remain available even when auto refresh is disabled. The shorter views respect the selected refresh interval as before.

The graphs preserve traffic and raw RTT peaks and transient rate extrema. Lines break at absent archive buckets. Archive starts at 1.13.0, with no artificial backfill. The footer/layout and native long-range rendering still require appliance verification.

## Compact overview (1.14.0+)

The default view shows four status cards and three charts: download and upload (mean/snapshot, peak, latest limit) and excess RTT (filtered and raw peak). Runtime diagnostics and advanced graphs/history are collapsed initially. Opening advanced graphs also enables transient limit extrema and RTT P90 in the primary charts. Technical metrics and all exports remain available; the change does not discard samples. Native layout verification remains pending.

See [security validation](security.md) before enabling management access for other accounts. Global read-only privilege blocks all mutation endpoints in addition to normal native ACL and POST/CSRF controls.

## Candidate MVC model verification (development)

The non-deployed `contrib/experimental/mvc/Settings.xml` model now includes lexical masks for runtime interface, target list and rate fields. OPNsense's native field validation is not a replacement for canonical IPv4, numeric range and cross-field checks. The management backend uses the same twelve-field service settings validator for the migration preview and reverse conversion of an existing candidate model. On an isolated appliance, the root-only command `/usr/local/bin/python3 /usr/local/opnsense/scripts/adaptive_sqm/management.py migration-verify` reports `absent`, `equivalent`, or `different` and the differing field names. It rejects missing, duplicate, unexpected or malformed fields, unsupported model versions and custom local rc options, and rechecks source revisions before returning. No values are written; no source switch, service restart or configd action. The comparison concerns the local rc fragment, not arbitrary external shell overrides or effective boot settings. Native serialization, restore from config backups, and automatic installer-driven cutover still require implementation and native testing. The installer does not deploy the candidate model yet.

References for the candidate field syntax: [OPNsense field types](https://docs.opnsense.org/development/frontend/models_fieldtypes.html) and [model design](https://docs.opnsense.org/development/frontend/models_design.html).
