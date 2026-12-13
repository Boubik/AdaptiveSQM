# Native read-only overview (1.8.0+)

This is an experimental integration, not an official OPNsense package. Normal `sh install.sh` installs and updates the overview automatically. Open **Services → AdaptiveSQM → Overview**, or the existing URL `/ui/adaptivesqm`.

The authenticated GET API `/api/adaptivesqm/overview/get` invokes a fixed read-only configd action. It returns selected measurements, not configuration XML, raw logs, journals, probe IPs or PIDs. There is no service control or configuration editing from the UI, and no new network listener. The privilege label is now **Services: AdaptiveSQM Overview**; its existing ACL identifier remains unchanged.

## Install and upgrade

```sh
sh install.sh
```

The installer checks UI files before stopping the controller. It migrates exact 1.7.0 files and tracks SHA-256 hashes of managed files. Locally modified or unrelated files are refused before deployment. File replacements are atomic individually and the deployer attempts to restore replaced files if a later write fails. This is not a crash-atomic package transaction. The controller is restored to its previous service state before UI deployment. If UI deployment fails afterwards, the controller upgrade may still be complete; inspect the error and service status.

Configd is restarted only when its action file changes or the action check fails. The shared menu/ACL caches are invalidated. To defer configd activation on a remote appliance:

```sh
sh install.sh --defer-configd
```

With independent console access, complete activation using `service configd restart` and `configctl adaptivesqm overview`. Do not restart configd during other configuration operations. To skip GUI deployment altogether, use `sh install.sh --no-ui`; this does not remove an existing UI. Install-only mode copies UI files but defers configd activation. Since 1.9.1 the separate UI installer is removed. Re-run `sh install.sh` from the matching version to repair missing managed GUI files without restarting the controller.

## Verification

```sh
service adaptive_sqm status
configctl adaptivesqm overview
```

Version 1.7.0 native CLI, configd and administrator GUI rendering were verified on an existing PPPoE installation. Native upgrades through 1.9.0 installed and rendered the GUI automatically. Test a dedicated non-admin account with and without the overview privilege; deny access to both page and API without the privilege. Native ACL enforcement remains unverified. Never expose the management UI publicly.

Since 1.9.0 the overview supports automatic refresh on/off, intervals of 5, 10, 15, 30, 60 or 120 seconds, and a manual Refresh button. Defaults are enabled and 15 seconds. Browser-local preferences are retained on reload; no firewall setting is changed. Measurements are still published approximately every 10 seconds, with history approximately once per minute. Paused values are explicitly labeled last-observed; no overlapping requests are scheduled. The history range selector shows the last 15, 60 or 120 minutes within the latest 120 stored rows. Graphs show download/upload traffic and limits, excess RTT/P90, and worker CPU since startup. Diagnostic values include IPFW calls/s, worker elapsed time, samples, missed quorum, writes and observed loaded throughput. Older history without latency windows leaves gaps. Missing samples remain gaps. History does not establish current availability.

If the menu is absent but the page opens directly, inspect `grep -n AdaptiveSQM /usr/local/opnsense/mvc/app/models/OPNsense/AdaptiveSQM/Menu/Menu.xml /var/lib/php/tmp/opnsense_menu_cache.xml` and log out/in or reload the browser. The Services menu structure follows native OPNsense examples. Current MVC configuration uses `/var/lib/php/tmp` (upstream `mvc/app/config/config.php`), rather than the old `/tmp`. Version 1.9.1 invalidates the two named cache files at both locations. If needed, delete only these two caches and refresh the browser. Do not widen ACLs to work around a missing menu. Native menu visibility remains to be confirmed.

To remove the preview, inspect the exact paths in deploy_ui.py and remove only AdaptiveSQM-owned files, not shared directories. Restart configd and invalidate the named menu/ACL caches in /var/lib/php/tmp and /tmp with console access. A native package lifecycle remains planned.

References: [OPNsense configd](https://docs.opnsense.org/development/backend/configd.html), [module example](https://docs.opnsense.org/development/examples/helloworld.html).
