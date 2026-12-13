#!/bin/sh
# Compatibility wrapper: normal install.sh now deploys the GUI.
set -eu
cd "$(dirname "$0")"
python=/usr/local/bin/python3
base=/usr/local/opnsense/scripts/adaptive_sqm
[ "$("$python" adaptive_sqm.py --version)" = "$("$python" "$base/adaptive_sqm.py" --version)" ] || {
    echo 'Install matching AdaptiveSQM version first'; exit 1;
}
exec "$python" deploy_ui.py "$@"
