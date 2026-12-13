#!/bin/sh
# Install only; no automatic start or configuration changes.
set -eu
[ "$(id -u)" -eq 0 ] || { echo 'Run as root on FreeBSD/OPNsense'; exit 1; }
[ "$(uname -s)" = FreeBSD ] || { echo 'FreeBSD required'; exit 1; }
cd "$(dirname "$0")"
python=/usr/local/bin/python3
"$python" -m py_compile adaptive_sqm.py supervise.py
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
printf '%s\n' 'Installed. Service not enabled or started. See README.md.'
