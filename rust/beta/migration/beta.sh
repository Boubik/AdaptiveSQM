#!/bin/sh
set -eu
PATH=/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH
umask 077
cd "$(dirname "$0")"
python=/usr/local/bin/python3
[ "$#" -eq 1 ] || { echo 'Choose check, test, apply, verify or rollback' >&2; exit 2; }
case "$1" in
    check|apply|rollback) exec "$python" -I -S -B switch.py "$1" ;;
    test)
        "$python" -I -S -B test_switch.py
        exec /bin/sh AdaptiveSQM-Beta/rust/beta/smoke.sh ;;
    verify) exec "$python" -I -S -B AdaptiveSQM-Beta/rust/beta/lab.py installed ;;
    *) echo 'Unknown action' >&2; exit 2 ;;
esac
