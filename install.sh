#!/bin/sh
# Install and enable the supervised service; active writes are opt-in.
set -eu
mode=observe
case "${1:-}" in
    ''|--observe) ;;
    --active) mode=active ;;
    --install-only) mode=install-only ;;
    -h|--help) echo 'Usage: sh install.sh [--observe|--active|--install-only]'; exit 0 ;;
    *) echo 'Unknown option; see --help' >&2; exit 2 ;;
esac
[ "$#" -le 1 ] || { echo 'Specify only one mode' >&2; exit 2; }
[ "$(id -u)" -eq 0 ] || { echo 'Run as root on FreeBSD/OPNsense'; exit 1; }
[ "$(uname -s)" = FreeBSD ] || { echo 'FreeBSD required'; exit 1; }
cd "$(dirname "$0")"
python=/usr/local/bin/python3
"$python" -m py_compile adaptive_sqm.py supervise.py
sh -n contrib/freebsd/adaptive_sqm
# Stop a managed service cleanly before replacing any files. Never kill a trial.
if [ -x /usr/local/etc/rc.d/adaptive_sqm ] && service adaptive_sqm onestatus >/dev/null 2>&1; then
    if [ "$mode" = install-only ]; then
        echo 'Stop AdaptiveSQM before an install-only upgrade'; exit 1
    fi
    service adaptive_sqm onestop
fi
if pgrep -f '[a]daptive_sqm.py|[s]upervise.py.*--interface' >/dev/null; then
    echo 'Stop existing AdaptiveSQM processes before installation'; exit 1
fi
if [ -e /var/db/adaptive_sqm/recovery.json ]; then
    echo 'Unresolved recovery journal; recover before updating'; exit 1
fi
base=/usr/local/opnsense/scripts/adaptive_sqm
install -d -m 0755 "$base" /usr/local/etc/rc.d /usr/local/etc/newsyslog.conf.d
install -d -m 0700 /var/db/adaptive_sqm /var/log/adaptive_sqm
stamp=$(date +%Y%m%d-%H%M%S)
for f in adaptive_sqm.py supervise.py; do
    if [ -f "$base/$f" ]; then cp -p "$base/$f" "$base/$f.$stamp.bak"; fi
    install -o root -g wheel -m 0750 "$f" "$base/$f"
done
for f in /usr/local/etc/rc.d/adaptive_sqm /usr/local/etc/newsyslog.conf.d/adaptive_sqm.conf; do
    if [ -f "$f" ]; then cp -p "$f" "$base/$(basename "$f").$stamp.bak"; fi
done
install -o root -g wheel -m 0555 contrib/freebsd/adaptive_sqm /usr/local/etc/rc.d/adaptive_sqm
install -o root -g wheel -m 0644 contrib/freebsd/newsyslog.conf /usr/local/etc/newsyslog.conf.d/adaptive_sqm.conf
if [ "$mode" = install-only ]; then
    echo 'Installed files only; boot settings unchanged.'
    exit 0
fi
# OPNsense discovers service-specific rc configuration at boot.
rcconf=/etc/rc.conf.d/adaptive_sqm
install -d -m 0755 /etc/rc.conf.d
if [ -f "$rcconf" ]; then cp -p "$rcconf" "$base/rc.conf.$stamp.bak"; fi
active=NO
[ "$mode" != active ] || active=YES
sysrc -f "$rcconf" adaptive_sqm_enable=YES adaptive_sqm_active="$active"
service adaptive_sqm start
printf '%s\n' "Installed; autostart enabled ($mode). Supervisor launched; check status and logs for readiness."
echo 'service adaptive_sqm status'
echo 'tail -n 20 /var/log/adaptive_sqm/service.jsonl'
