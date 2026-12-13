# Experimental native overview (1.7.0)

This is a read-only integration preview, not an official OPNsense package. The normal installer installs only the local overview reader. It does not deploy web files, change privileges, or reload configd.

The overview calls the authenticated OPNsense API at `/api/adaptivesqm/overview/get`, which calls one fixed configd action with no supplied arguments. The action projects only selected live and historical measurements; it does not return configuration XML, raw logs, recovery journal, probe addresses or internal process IDs. It performs no shaper writes, service control, or configuration edits. The dedicated privilege is **Firewall: AdaptiveSQM Overview**. No new TCP listener is created.

## Local check

After installing version 1.7.0:

```sh
/usr/local/bin/python3 /usr/local/opnsense/scripts/adaptive_sqm/overview.py
```

Expect schema 1, available, sample, history_available and up to 120 history rows. A stopped or stale worker has available=false and sample=null, independently of historical samples.

## Optional UI installation

Use a test appliance or independent console access. From the reviewed 1.7.0 source tree after the normal installation:

```sh
sh install-ui.sh
```

The installer copies only the six integration files, refuses conflicting existing files, and does not restart anything. It is not a transactional package installer. Review the paths in its manifest if installation fails partway. To activate the integration, restart configd and invalidate only the documented menu/ACL caches:

```sh
service configd restart
rm -f /tmp/opnsense_menu_cache.xml /tmp/opnsense_acl_cache.json
configctl adaptivesqm overview
```

This restart affects the shared OPNsense configuration daemon, so do not perform it during other configuration operations. Refresh the web interface and open Firewall → AdaptiveSQM → Overview, or navigate to `/ui/adaptivesqm` on the existing authenticated management interface.

Test with an administrator, then with a dedicated non-admin test account with and without the new privilege. Verify that both the page and API deny access without the privilege. Do not grant broad administrator privileges as a workaround. Native API routing, ACL enforcement, Volt rendering and configd integration remain unverified on an appliance. Do not deploy the UI on an Internet-exposed management interface.

The page refreshes every 15 seconds and shows current limits, WAN traffic, probe health, filtered excess RTT and recent history. A graph does not connect missing or widely separated measurements. History is not a live health indicator.

## Removal / upgrades

The normal controller upgrade does not manage UI files. To remove the preview, review the six paths in install-ui.sh and remove only the files installed by that script; do not remove shared directories. Restart configd and invalidate the same caches with console access. A subsequent UI installer refuses to overwrite a differing file, so UI upgrades require explicit review until the package lifecycle is implemented.

References: [OPNsense configd](https://docs.opnsense.org/development/backend/configd.html), [module example](https://docs.opnsense.org/development/examples/helloworld.html), [ACL](https://docs.opnsense.org/development/components/acl.html).
