#!/bin/sh
# No service, live counters, account provisioning or kernel shaper access.
set -eu
PATH=/bin:/usr/bin:/sbin:/usr/sbin:/usr/local/bin
export PATH
umask 022
cd "$(dirname "$0")/../.."
python=/usr/local/bin/python3
"$python" -I -S -B rust/beta/lab.py verify
sh -n install.sh
sh -n contrib/freebsd/adaptive_sqm
"$python" -I -S -B rust/beta/accept.py
"$python" -I -S -B rust/beta/transaction.py
"$python" -I -S -B rust/beta/lab.py verify
echo 'PASS: offline Beta checks only. No service installed or started.'
