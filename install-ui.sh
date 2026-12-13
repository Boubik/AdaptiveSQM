#!/bin/sh
# Explicit experimental UI deployment; no service or firewall restart.
set -eu
[ "$(id -u)" -eq 0 ] && [ "$(uname -s)" = FreeBSD ] || { echo 'Run as root on OPNsense'; exit 1; }
cd "$(dirname "$0")"
base=/usr/local/opnsense
python=/usr/local/bin/python3
expected=$("$python" adaptive_sqm.py --version)
actual=$("$python" "$base/scripts/adaptive_sqm/adaptive_sqm.py" --version)
[ "$expected" = "$actual" ] || { echo 'Install matching AdaptiveSQM version first'; exit 1; }
[ -f "$base/scripts/adaptive_sqm/overview.py" ] || { echo 'Overview backend missing'; exit 1; }
manifest='service/conf/actions.d/actions_adaptivesqm.conf
mvc/app/controllers/OPNsense/AdaptiveSQM/IndexController.php
mvc/app/controllers/OPNsense/AdaptiveSQM/Api/OverviewController.php
mvc/app/models/OPNsense/AdaptiveSQM/ACL/ACL.xml
mvc/app/models/OPNsense/AdaptiveSQM/Menu/Menu.xml
mvc/app/views/OPNsense/AdaptiveSQM/index.volt'
# Refuse to overwrite modified or unrelated files. Identical files are safe.
for rel in $manifest; do
    src="contrib/opnsense/$rel"
    dst="$base/$rel"
    [ -f "$src" ] || { echo "Missing source: $rel"; exit 1; }
    if [ -L "$dst" ] || { [ -e "$dst" ] && ! cmp -s "$src" "$dst"; }; then
        echo "Existing different file: $dst; inspect manually"; exit 1
    fi
    case "$rel" in *.php) /usr/local/bin/php -l "$src" >/dev/null ;; esac
done
for rel in $manifest; do
    dst="$base/$rel"
    if [ ! -d "$(dirname "$dst")" ]; then
        install -d -o root -g wheel -m 0755 "$(dirname "$dst")"
    fi
    if [ ! -e "$dst" ]; then
        install -o root -g wheel -m 0644 "contrib/opnsense/$rel" "$dst"
    fi
done
echo 'Read-only AdaptiveSQM overview files installed.'
echo 'No services restarted. With independent console access, restart configd and invalidate menu/ACL caches as documented in docs/native-ui.md.'
