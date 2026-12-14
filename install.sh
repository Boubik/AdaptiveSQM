#!/bin/sh
# Version-aware install/update; preserve existing service configuration.
set -eu
mode=auto
force=NO
ui=YES
ui_restart=YES
migration_token=
reviewed_scope=NO
for arg in "$@"; do
    case "$arg" in
        --dry-run|--observe|--active|--install-only|--check|--uninstall|--uninstall-check|--backup-check|--prune-backups|--check-updates|--check-updates-rc|--check-identity|--cancel-resume)
            [ "$mode" = auto ] || { echo 'Specify one mode' >&2; exit 2; }
            mode=${arg#--}
            [ "$mode" != dry-run ] || mode=observe ;;
        --migration-review|--migration-commit=*)
            [ "$mode" = auto ] || { echo 'Specify one mode' >&2; exit 2; }
            case "$arg" in
                --migration-review) mode=migration-review ;;
                *) mode=migration-commit; migration_token=${arg#--migration-commit=} ;;
            esac ;;
        --reviewed-ownership-scope) reviewed_scope=YES ;;
        --provision-identity) echo 'Experimental identity provisioning is not enabled in this candidate.' >&2; exit 2 ;;
        --force) force=YES ;;
        --no-ui) ui=NO ;;
        --defer-configd) ui_restart=NO ;;
        -h|--help) echo 'Usage: sh install.sh [--dry-run|--install-only|--check|--uninstall-check|--uninstall|--backup-check|--prune-backups|--check-updates|--check-updates-rc|--check-identity|--cancel-resume] [--force] [--no-ui] [--defer-configd] (legacy --active/--observe supported). Explicit stopped migration: --migration-review or --migration-commit=TOKEN --reviewed-ownership-scope (installed bundle required).'; exit 0 ;;
        *) echo 'Unknown option; see --help' >&2; exit 2 ;;
    esac
done
case "$mode" in
    migration-review)
        [ "$reviewed_scope:$force:$ui:$ui_restart" = NO:NO:YES:YES ] || { echo 'Incompatible migration options' >&2; exit 2; } ;;
    migration-commit)
        [ "$reviewed_scope:$force:$ui:$ui_restart" = YES:NO:YES:YES ] || { echo 'Explicit ownership scope review required; incompatible options refused' >&2; exit 2; }
        [ "${#migration_token}" -eq 64 ] || { echo 'Invalid migration token' >&2; exit 2; }
        case "$migration_token" in *[!0-9a-f]*) echo 'Invalid migration token' >&2; exit 2 ;; esac ;;
    *) [ "$reviewed_scope" = NO ] || { echo 'Scope review requires migration commit' >&2; exit 2; } ;;
esac
[ "$(id -u)" -eq 0 ] || { echo 'Run as root on FreeBSD/OPNsense'; exit 1; }
[ "$(uname -s)" = FreeBSD ] || { echo 'FreeBSD required'; exit 1; }
cd "$(dirname "$0")"
python=/usr/local/bin/python3
base=/usr/local/opnsense/scripts/adaptive_sqm
rcconf=/etc/rc.conf.d/adaptive_sqm
rcfile=/usr/local/etc/rc.d/adaptive_sqm
# Migration runs the installed verified bundle, never checkout account code.
# The child acquires all lifecycle locks itself; do not pre-acquire fd 9.
case "$mode" in
    migration-review|migration-commit)
        "$python" -I -B install_guard.py
        entry="$base/contrib/experimental/supervised_entry.py"
        [ -f "$entry" ] || { echo 'Install reviewed dormant bundle first.' >&2; exit 1; }
        if [ "$mode" = migration-review ]; then
            exec "$python" -I -S -B "$entry" --migration-review
        fi
        exec "$python" -I -S -B "$entry" --migration-commit "$migration_token" --reviewed-ownership-scope ;;
esac
if [ "$mode" = check-identity ]; then
    [ "$force:$ui:$ui_restart" = NO:YES:YES ] || { echo 'Incompatible identity options' >&2; exit 2; }
    exec "$python" -I -B scripts/identity_preflight.py
fi
"$python" install_guard.py
# Read-only operations never create a lock file. Mutating commands hold
# one inherited BSD flock through preflight, stop, copy, start and UI.
case "$mode" in
    check|check-updates|check-updates-rc|uninstall-check|backup-check) ;;
    *)
        lockpath=$("$python" upgrade.py lock-prepare)
        exec 9<>"$lockpath"
        "$python" upgrade.py lock-acquire || { echo 'Installer lock unavailable; inspect concurrent installation.' >&2; exit 1; }
        "$python" install_guard.py ;;
esac
case "$mode" in
    cancel-resume)
        [ "$force:$ui:$ui_restart" = NO:YES:YES ] || { echo 'Incompatible resume options' >&2; exit 2; }
        "$python" upgrade.py recover
        exec "$python" upgrade.py resume-cancel ;;
esac
case "$mode" in
    check-updates|check-updates-rc)
        [ "$force:$ui:$ui_restart" = NO:YES:YES ] || { echo 'Incompatible update check options' >&2; exit 2; }
        if [ -f "$base/adaptive_sqm.py" ]; then
            installed=$("$python" "$base/adaptive_sqm.py" --version)
            installed=${installed#AdaptiveSQM }
        else
            installed=$("$python" upgrade.py detect-missing-controller)
        fi
        [ "$installed" != none ] || { echo 'AdaptiveSQM is not installed.' >&2; exit 1; }
        channel=stable
        [ "$mode" != check-updates-rc ] || channel=candidate
        exec "$python" release_check.py --channel "$channel" --installed "$installed" ;;
    uninstall-check|backup-check|prune-backups)
        [ "$force:$ui:$ui_restart" = NO:YES:YES ] || { echo 'Incompatible maintenance options' >&2; exit 2; }
        exec "$python" upgrade.py "$mode" ;;
    uninstall)
        [ "$force:$ui:$ui_restart" = NO:YES:YES ] || { echo 'Incompatible maintenance options' >&2; exit 2; }
        "$python" upgrade.py recover
        "$python" upgrade.py uninstall-check
        # Require an explicit stopped service; do not kill a trial or
        # reset an active shaper as part of removal.
        exec "$python" upgrade.py uninstall --stamp "$(date +%Y%m%d-%H%M%S)-$$" ;;
esac
# Repair only a provably interrupted core transaction; --check is read-only.
if [ "$mode" != check ]; then "$python" upgrade.py recover; fi
upgrade_step() {
    if [ "$ui" = YES ]; then "$python" upgrade.py "$@" --with-ui
    else "$python" upgrade.py "$@"
    fi
}
upgrade_step check
candidate=$("$python" adaptive_sqm.py --version | sed 's/^AdaptiveSQM //')
if [ -f "$base/adaptive_sqm.py" ]; then
    installed=$("$python" "$base/adaptive_sqm.py" --version | sed 's/^AdaptiveSQM //')
else
    installed=$("$python" upgrade.py detect-missing-controller)
fi
printf 'Installed version: %s\nSource version:    %s\n' "$installed" "$candidate"
# Strict version precedence: 1.0.0-rc1 < 1.0.0; legacy 0.5/0.6 supported.
comparison=$("$python" release_check.py --compare "$installed" "$candidate")
if [ "$mode" = check ]; then
    printf 'Version comparison: %s\n' "$comparison"
    exit 0
fi
[ "$comparison" != older ] || { echo 'Downgrade refused; use a newer source checkout.' >&2; exit 1; }
resume=$("$python" upgrade.py resume-check --previous-version "$installed" --target-version "$candidate")
if [ "$resume" = YES ] && [ "$mode" != auto ]; then
    echo 'Interrupted normal upgrade; rerun install.sh without mode options or cancel resume while stopped.' >&2
    exit 1
fi
report_health() {
    if "$python" "$base/adaptive_sqm.py" --health --health-wait 15; then
        echo 'Worker reports fresh metrics, probe quorum and calibrated baseline.'
    else
        echo 'Files installed; worker readiness not confirmed. Check service adaptive_sqm health and diagnostics.' >&2
    fi
}
ui_deploy() {
    [ "$ui" = YES ] || return 0
    if [ "$ui_restart" = NO ] || [ "$mode" = install-only ]; then
        "$python" deploy_ui.py --activate-only --no-restart
    elif [ "$copy" = YES ]; then
        "$python" deploy_ui.py --activate-only --reload
    else
        "$python" deploy_ui.py --activate-only
    fi
}
if [ "$ui" = YES ]; then "$python" deploy_ui.py --check; fi
copy=YES
if [ "$comparison" = same ] && [ "$force" = NO ]; then
    # Repair interrupted/incomplete same-version installation instead of
    # assuming the version string proves that all components are present.
    if "$python" -c 'import upgrade,sys; sys.exit(not upgrade.metadata_matches(sys.argv[2]) or bool(upgrade.plan(with_ui=sys.argv[1]=="YES")))' "$ui" "$candidate"; then copy=NO; fi
fi
if [ "$copy" = NO ] && [ "$mode" = auto ]; then
    if [ "$resume" = YES ]; then
        # Reuse the normal start path only when the receipt and rc hashes
        # remain valid. Never restart an already running daemon.
        "$python" upgrade.py resume-start 9>&-
        ui_deploy
        "$python" upgrade.py resume-complete
        report_health
        echo 'Interrupted upgrade completed; previous running state restored.'
    else
        ui_deploy
        echo 'Already up to date; configuration and running service unchanged.'
    fi
    exit 0
fi
if [ "$copy" = NO ] && [ "$mode" = install-only ]; then
    ui_deploy
    echo 'Already up to date; nothing to install.'; exit 0
fi
"$python" -m py_compile sqm_controller.py adaptive_sqm.py supervise.py overview.py deploy_ui.py management.py diagnostics.py upgrade.py release_check.py
sh -n contrib/freebsd/adaptive_sqm
[ -f stage_shaper.php ] || { echo "Missing native setup helper"; exit 1; }
/usr/local/bin/php -l stage_shaper.php >/dev/null
/usr/local/bin/php -l activate_shaper.php >/dev/null
was_running=NO
if [ -x "$rcfile" ]; then
    was_running=$("$python" -c 'import management as m; print("YES" if m.running() else "NO")' 9>&-)
fi
if [ "$mode" = install-only ] && [ "$was_running" = YES ]; then
    echo 'Stop AdaptiveSQM before an install-only upgrade'; exit 1
fi
# Record the normal-upgrade restart intent before stopping the old daemon.
if [ "$mode" = auto ] && [ "$was_running" = YES ] && [ "$resume" = NO ]; then
    "$python" upgrade.py resume-prepare --previous-version "$installed" --target-version "$candidate"
    resume=YES
fi
# A foreground trial must not be killed. Managed stop performs guarded recovery.
if [ "$was_running" = YES ]; then service adaptive_sqm onestop 9>&-; fi
if pgrep -f '[a]daptive_sqm.py|[s]upervise.py.*--interface' >/dev/null; then
    echo 'Stop existing AdaptiveSQM processes before installation'; exit 1
fi
if [ -e /var/db/adaptive_sqm/recovery.json ] || [ -L /var/db/adaptive_sqm/recovery.json ]; then
    echo 'Unresolved recovery journal; recover before updating or changing mode'; exit 1
fi
install -d -m 0755 "$base" /usr/local/etc/rc.d /usr/local/etc/newsyslog.conf.d /etc/rc.conf.d
install -d -m 0700 /var/db/adaptive_sqm /var/log/adaptive_sqm
stamp=$(date +%Y%m%d-%H%M%S)-$$
# Refuse backup collisions before copying (including dangling links).
for f in sqm_controller.py adaptive_sqm.py supervise.py overview.py management.py diagnostics.py release_check.py stage_shaper.php activate_shaper.php installed.json adaptive_sqm adaptive_sqm.conf rc.conf; do
    if [ -e "$base/$f.$stamp.bak" ] || [ -L "$base/$f.$stamp.bak" ]; then
        echo 'Backup collision; installation refused' >&2; exit 1
    fi
done
if [ "$copy" = YES ]; then
    commit=$(git rev-parse HEAD 2>/dev/null || echo unknown)
    if ! upgrade_step apply --stamp "$stamp" --previous-version "$installed" --source-commit "$commit"; then
        echo "Upgrade failed. Check recovery/upgrade receipts and service status before restarting." >&2
        exit 1
    fi
fi
if [ "$mode" = install-only ]; then
    if [ "$installed" = none ] && [ ! -f "$rcconf" ]; then sysrc -f "$rcconf" adaptive_sqm_enable=NO adaptive_sqm_active=NO; fi
    ui_deploy; echo "Installed $candidate; existing boot settings unchanged."; exit 0
fi
# A normal upgrade keeps ALL existing settings, including enable/active.
# Fresh verified installations default to observe; only explicit --active enables writes.
if [ -f "$rcconf" ]; then cp -p "$rcconf" "$base/rc.conf.$stamp.bak"; fi
start=NO
# A new installation without a verified compatible shaper must not start
# the active writer or loop forever in waiting_wan.
if [ "$installed" = none ] && ! "$python" "$base/adaptive_sqm.py" --setup-plan >/dev/null; then
    sysrc -f "$rcconf" adaptive_sqm_enable=NO adaptive_sqm_active=NO
    echo "Installed $candidate; setup required. Service and autostart remain disabled."
    echo "Run service adaptive_sqm setup; see docs/setup-wizard.md."
    ui_deploy
    exit 0
fi
if [ "$mode" = active ] || [ "$mode" = observe ] || { [ "$installed" = none ] && [ ! -f "$rcconf" ]; }; then
    active=NO; [ "$mode" != active ] || active=YES
    sysrc -f "$rcconf" adaptive_sqm_enable=YES adaptive_sqm_active="$active"
    start=YES
elif [ "$was_running" = YES ] || [ "$resume" = YES ]; then
    start=YES
fi
if [ "$resume" = YES ]; then
    [ "$("$python" upgrade.py resume-check --previous-version "$candidate" --target-version "$candidate")" = YES ]
fi
if [ "$start" = YES ]; then
    if [ "$resume" = YES ]; then "$python" upgrade.py resume-start 9>&-
    else service adaptive_sqm onestart 9>&-
    fi
fi
# GUI files were already installed in the same transaction as the core.
# Activate configd after restoring the previous service state.
ui_deploy
if [ "$resume" = YES ]; then "$python" upgrade.py resume-complete; fi
printf 'Installed version: %s\n' "$candidate"
echo 'Service configuration:'
if [ -f "$rcconf" ]; then cat "$rcconf"; else echo "No local rc fragment; existing system rc settings retained."; fi
service adaptive_sqm onestatus 9>&- || true
if [ "$start" = YES ]; then report_health; fi
echo 'Check /var/log/adaptive_sqm/service.jsonl for readiness.'
 || { echo 'Invalid migration token' >&2; exit 2; } ;;
    *) [ "$reviewed_scope" = NO ] || { echo 'Scope review requires migration commit' >&2; exit 2; } ;;
esac
[ "$(id -u)" -eq 0 ] || { echo 'Run as root on FreeBSD/OPNsense'; exit 1; }
[ "$(uname -s)" = FreeBSD ] || { echo 'FreeBSD required'; exit 1; }
cd "$(dirname "$0")"
python=/usr/local/bin/python3
base=/usr/local/opnsense/scripts/adaptive_sqm
rcconf=/etc/rc.conf.d/adaptive_sqm
rcfile=/usr/local/etc/rc.d/adaptive_sqm
if [ "$mode" = check-identity ]; then
    [ "$force:$ui:$ui_restart" = NO:YES:YES ] || { echo 'Incompatible identity options' >&2; exit 2; }
    exec "$python" -I -B scripts/identity_preflight.py
fi
"$python" install_guard.py
# Read-only operations never create a lock file. Mutating commands hold
# one inherited BSD flock through preflight, stop, copy, start and UI.
case "$mode" in
    check|check-updates|check-updates-rc|uninstall-check|backup-check) ;;
    *)
        lockpath=$("$python" upgrade.py lock-prepare)
        exec 9<>"$lockpath"
        "$python" upgrade.py lock-acquire || { echo 'Installer lock unavailable; inspect concurrent installation.' >&2; exit 1; }
        "$python" install_guard.py ;;
esac
case "$mode" in
    cancel-resume)
        [ "$force:$ui:$ui_restart" = NO:YES:YES ] || { echo 'Incompatible resume options' >&2; exit 2; }
        "$python" upgrade.py recover
        exec "$python" upgrade.py resume-cancel ;;
esac
case "$mode" in
    check-updates|check-updates-rc)
        [ "$force:$ui:$ui_restart" = NO:YES:YES ] || { echo 'Incompatible update check options' >&2; exit 2; }
        if [ -f "$base/adaptive_sqm.py" ]; then
            installed=$("$python" "$base/adaptive_sqm.py" --version)
            installed=${installed#AdaptiveSQM }
        else
            installed=$("$python" upgrade.py detect-missing-controller)
        fi
        [ "$installed" != none ] || { echo 'AdaptiveSQM is not installed.' >&2; exit 1; }
        channel=stable
        [ "$mode" != check-updates-rc ] || channel=candidate
        exec "$python" release_check.py --channel "$channel" --installed "$installed" ;;
    uninstall-check|backup-check|prune-backups)
        [ "$force:$ui:$ui_restart" = NO:YES:YES ] || { echo 'Incompatible maintenance options' >&2; exit 2; }
        exec "$python" upgrade.py "$mode" ;;
    uninstall)
        [ "$force:$ui:$ui_restart" = NO:YES:YES ] || { echo 'Incompatible maintenance options' >&2; exit 2; }
        "$python" upgrade.py recover
        "$python" upgrade.py uninstall-check
        # Require an explicit stopped service; do not kill a trial or
        # reset an active shaper as part of removal.
        exec "$python" upgrade.py uninstall --stamp "$(date +%Y%m%d-%H%M%S)-$$" ;;
esac
# Repair only a provably interrupted core transaction; --check is read-only.
if [ "$mode" != check ]; then "$python" upgrade.py recover; fi
upgrade_step() {
    if [ "$ui" = YES ]; then "$python" upgrade.py "$@" --with-ui
    else "$python" upgrade.py "$@"
    fi
}
upgrade_step check
candidate=$("$python" adaptive_sqm.py --version | sed 's/^AdaptiveSQM //')
if [ -f "$base/adaptive_sqm.py" ]; then
    installed=$("$python" "$base/adaptive_sqm.py" --version | sed 's/^AdaptiveSQM //')
else
    installed=$("$python" upgrade.py detect-missing-controller)
fi
printf 'Installed version: %s\nSource version:    %s\n' "$installed" "$candidate"
# Strict version precedence: 1.0.0-rc1 < 1.0.0; legacy 0.5/0.6 supported.
comparison=$("$python" release_check.py --compare "$installed" "$candidate")
if [ "$mode" = check ]; then
    printf 'Version comparison: %s\n' "$comparison"
    exit 0
fi
[ "$comparison" != older ] || { echo 'Downgrade refused; use a newer source checkout.' >&2; exit 1; }
resume=$("$python" upgrade.py resume-check --previous-version "$installed" --target-version "$candidate")
if [ "$resume" = YES ] && [ "$mode" != auto ]; then
    echo 'Interrupted normal upgrade; rerun install.sh without mode options or cancel resume while stopped.' >&2
    exit 1
fi
report_health() {
    if "$python" "$base/adaptive_sqm.py" --health --health-wait 15; then
        echo 'Worker reports fresh metrics, probe quorum and calibrated baseline.'
    else
        echo 'Files installed; worker readiness not confirmed. Check service adaptive_sqm health and diagnostics.' >&2
    fi
}
ui_deploy() {
    [ "$ui" = YES ] || return 0
    if [ "$ui_restart" = NO ] || [ "$mode" = install-only ]; then
        "$python" deploy_ui.py --activate-only --no-restart
    elif [ "$copy" = YES ]; then
        "$python" deploy_ui.py --activate-only --reload
    else
        "$python" deploy_ui.py --activate-only
    fi
}
if [ "$ui" = YES ]; then "$python" deploy_ui.py --check; fi
copy=YES
if [ "$comparison" = same ] && [ "$force" = NO ]; then
    # Repair interrupted/incomplete same-version installation instead of
    # assuming the version string proves that all components are present.
    if "$python" -c 'import upgrade,sys; sys.exit(not upgrade.metadata_matches(sys.argv[2]) or bool(upgrade.plan(with_ui=sys.argv[1]=="YES")))' "$ui" "$candidate"; then copy=NO; fi
fi
if [ "$copy" = NO ] && [ "$mode" = auto ]; then
    if [ "$resume" = YES ]; then
        # Reuse the normal start path only when the receipt and rc hashes
        # remain valid. Never restart an already running daemon.
        "$python" upgrade.py resume-start 9>&-
        ui_deploy
        "$python" upgrade.py resume-complete
        report_health
        echo 'Interrupted upgrade completed; previous running state restored.'
    else
        ui_deploy
        echo 'Already up to date; configuration and running service unchanged.'
    fi
    exit 0
fi
if [ "$copy" = NO ] && [ "$mode" = install-only ]; then
    ui_deploy
    echo 'Already up to date; nothing to install.'; exit 0
fi
"$python" -m py_compile sqm_controller.py adaptive_sqm.py supervise.py overview.py deploy_ui.py management.py diagnostics.py upgrade.py release_check.py
sh -n contrib/freebsd/adaptive_sqm
[ -f stage_shaper.php ] || { echo "Missing native setup helper"; exit 1; }
/usr/local/bin/php -l stage_shaper.php >/dev/null
/usr/local/bin/php -l activate_shaper.php >/dev/null
was_running=NO
if [ -x "$rcfile" ]; then
    was_running=$("$python" -c 'import management as m; print("YES" if m.running() else "NO")' 9>&-)
fi
if [ "$mode" = install-only ] && [ "$was_running" = YES ]; then
    echo 'Stop AdaptiveSQM before an install-only upgrade'; exit 1
fi
# Record the normal-upgrade restart intent before stopping the old daemon.
if [ "$mode" = auto ] && [ "$was_running" = YES ] && [ "$resume" = NO ]; then
    "$python" upgrade.py resume-prepare --previous-version "$installed" --target-version "$candidate"
    resume=YES
fi
# A foreground trial must not be killed. Managed stop performs guarded recovery.
if [ "$was_running" = YES ]; then service adaptive_sqm onestop 9>&-; fi
if pgrep -f '[a]daptive_sqm.py|[s]upervise.py.*--interface' >/dev/null; then
    echo 'Stop existing AdaptiveSQM processes before installation'; exit 1
fi
if [ -e /var/db/adaptive_sqm/recovery.json ] || [ -L /var/db/adaptive_sqm/recovery.json ]; then
    echo 'Unresolved recovery journal; recover before updating or changing mode'; exit 1
fi
install -d -m 0755 "$base" /usr/local/etc/rc.d /usr/local/etc/newsyslog.conf.d /etc/rc.conf.d
install -d -m 0700 /var/db/adaptive_sqm /var/log/adaptive_sqm
stamp=$(date +%Y%m%d-%H%M%S)-$$
# Refuse backup collisions before copying (including dangling links).
for f in sqm_controller.py adaptive_sqm.py supervise.py overview.py management.py diagnostics.py release_check.py stage_shaper.php activate_shaper.php installed.json adaptive_sqm adaptive_sqm.conf rc.conf; do
    if [ -e "$base/$f.$stamp.bak" ] || [ -L "$base/$f.$stamp.bak" ]; then
        echo 'Backup collision; installation refused' >&2; exit 1
    fi
done
if [ "$copy" = YES ]; then
    commit=$(git rev-parse HEAD 2>/dev/null || echo unknown)
    if ! upgrade_step apply --stamp "$stamp" --previous-version "$installed" --source-commit "$commit"; then
        echo "Upgrade failed. Check recovery/upgrade receipts and service status before restarting." >&2
        exit 1
    fi
fi
if [ "$mode" = install-only ]; then
    if [ "$installed" = none ] && [ ! -f "$rcconf" ]; then sysrc -f "$rcconf" adaptive_sqm_enable=NO adaptive_sqm_active=NO; fi
    ui_deploy; echo "Installed $candidate; existing boot settings unchanged."; exit 0
fi
# A normal upgrade keeps ALL existing settings, including enable/active.
# Fresh verified installations default to observe; only explicit --active enables writes.
if [ -f "$rcconf" ]; then cp -p "$rcconf" "$base/rc.conf.$stamp.bak"; fi
start=NO
# A new installation without a verified compatible shaper must not start
# the active writer or loop forever in waiting_wan.
if [ "$installed" = none ] && ! "$python" "$base/adaptive_sqm.py" --setup-plan >/dev/null; then
    sysrc -f "$rcconf" adaptive_sqm_enable=NO adaptive_sqm_active=NO
    echo "Installed $candidate; setup required. Service and autostart remain disabled."
    echo "Run service adaptive_sqm setup; see docs/setup-wizard.md."
    ui_deploy
    exit 0
fi
if [ "$mode" = active ] || [ "$mode" = observe ] || { [ "$installed" = none ] && [ ! -f "$rcconf" ]; }; then
    active=NO; [ "$mode" != active ] || active=YES
    sysrc -f "$rcconf" adaptive_sqm_enable=YES adaptive_sqm_active="$active"
    start=YES
elif [ "$was_running" = YES ] || [ "$resume" = YES ]; then
    start=YES
fi
if [ "$resume" = YES ]; then
    [ "$("$python" upgrade.py resume-check --previous-version "$candidate" --target-version "$candidate")" = YES ]
fi
if [ "$start" = YES ]; then
    if [ "$resume" = YES ]; then "$python" upgrade.py resume-start 9>&-
    else service adaptive_sqm onestart 9>&-
    fi
fi
# GUI files were already installed in the same transaction as the core.
# Activate configd after restoring the previous service state.
ui_deploy
if [ "$resume" = YES ]; then "$python" upgrade.py resume-complete; fi
printf 'Installed version: %s\n' "$candidate"
echo 'Service configuration:'
if [ -f "$rcconf" ]; then cat "$rcconf"; else echo "No local rc fragment; existing system rc settings retained."; fi
service adaptive_sqm onestatus 9>&- || true
if [ "$start" = YES ]; then report_health; fi
echo 'Check /var/log/adaptive_sqm/service.jsonl for readiness.'
