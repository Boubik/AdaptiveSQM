#!/bin/sh
# Git operations affect only this checkout. No command starts or stops a service.
set -eu
PATH=/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH
unset CDPATH
cd "$(dirname "$0")"
branch=feature/2.0-rust-beta
case "${1-help}" in
    update)
        url=$(git remote get-url origin)
        [ "$#" -eq 1 ] && [ "$(git branch --show-current)" = "$branch" ] &&
            [ "${url%.git}" = https://github.com/Boubik/AdaptiveSQM ] ||
            { echo "Expected $branch and the official HTTPS origin." >&2; exit 1; }
        changes=$(git status --porcelain --untracked-files=normal)
        [ -z "$changes" ] || { echo 'Checkout busy or changed. Review git status.' >&2; exit 1; }
        git fetch --no-tags origin "refs/heads/$branch:refs/remotes/origin/$branch"
        git merge-base --is-ancestor HEAD "origin/$branch" ||
            { echo 'Local history differs. No reset performed.' >&2; exit 1; }
        exec git merge --ff-only "origin/$branch" ;;
    help|-h|--help)
        echo 'Checkout only: update'
        echo 'Offline: selftest | selftest3 (editor switches) | test or test3 (FreeBSD)'
        echo 'Inspect: plan3 (preview) | status | verify | monitor (60 s) | report | watch (1 h)'
        echo 'Read-only running editor: check2 | check3 (wait for ready, then measure one minute)'
        echo 'Stopped only: backup (Beta 1, 2 Editor, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14 or 15) | migrate (RC40 to Beta 1) | apply (Beta 1 to 2) | fast | rollback (to RC40)'
        echo 'Stopped lab only: beta3 (Beta 2 Editor to 3) | beta2 (return to Beta 2 Editor or recover interrupted switch)'
        echo 'Beta 4 lab offline: selftest4 | test4 (FreeBSD) | timing4 (FreeBSD virtual worker launches)'
        echo 'Read-only: plan4 (3/4 switch preview) | check4 (running Beta 4)'
        echo 'Stopped lab only: beta4 (3 to 4) | back3 (4 to 3 or interrupted 3/4 recovery). Both back up automatically.'
        echo 'Beta 5 lab offline: selftest5 | test5 (FreeBSD) | timing5 (FreeBSD virtual worker launches)'
        echo 'Read-only: plan5 (4/5 switch preview) | check5 (running Beta 5)'
        echo 'Stopped lab only: beta5 (4 to 5) | back4 (5 to 4 or interrupted 4/5 recovery). Both back up automatically.'
        echo 'Beta 6 lab offline: selftest6 (5/6 switches and startup guard) | test6 (FreeBSD) | timing6 (FreeBSD)'
        echo "Read-only: plan6 (5/6 switch preview) | check6 (running Beta 6)"
        echo "Stopped lab only: beta6 (5 to 6) | back5 (6 to 5 or interrupted 5/6 recovery). Both back up before a new switch."
        echo "Beta 7 lab: selftest7 (6/7 switches) | test7 (also FreeBSD smoke and staged round trip)"
        echo "Read-only: plan7 (6/7 switch preview) | check7 (running Beta 7)"
        echo "Stopped lab only: beta7 (6 to 7) | back6 (7 to 6 or interrupted 6/7 recovery). Both back up before a new switch."
        echo "Beta 8 lab: selftest8 (7/8 switches) | test8 (FreeBSD smoke and staged round trip)"
        echo "Read-only: plan8 (7/8 switch preview) | check8 (running Beta 8)"
        echo "Stopped lab only: beta8 (7 to 8) | back7 (8 to 7 or interrupted 7/8 recovery). Both back up before a new switch."
        echo "Beta 9 lab: selftest9 (8/9 switches and signed simulations) | test9 (FreeBSD smoke and staged round trip)"
        echo "Read-only: plan9 (8/9 switch preview) | check9 (running Beta 9)"
        echo "Stopped lab only: beta9 (8 to 9) | back8 (9 to 8 or interrupted 8/9 recovery). Both back up before a new switch."
        echo "Beta 10 lab: selftest10 (9/10 switches and signed simulations) | test10 (FreeBSD smoke and staged round trip)"
        echo "Read-only: plan10 (9/10 switch preview) | check10 (running Beta 10)"
        echo "Stopped lab only: beta10 (9 to 10) | back9 (10 to 9 or interrupted 9/10 recovery). Both back up before a new switch."
        echo "Beta 11: selftest11 (switch simulations) | test11 (also FreeBSD smoke and staged round trip)"
        echo "Read-only: plan11 (10/11 preview) | check11 (running Beta 11)"
        echo "Stopped only: beta11 (10 to 11) | back10 (11 to 10 or interrupted switch recovery)"
        echo "Beta 12 rate epoch fix: selftest12 | test12 (FreeBSD) | plan12 | check12"
        echo "Stopped only: beta12 (11 to 12) | back11 (12 to 11 or interrupted switch recovery)"
        echo "Beta 16 offline only: selftest16 | test16 (FreeBSD smoke and staged round trip)"
        echo "Beta 15: selftest15 (switch simulations) | test15 (also FreeBSD smoke and staged round trip)"
        echo "Read-only: plan15 (14/15 preview) | check15 (running Beta 15)"
        echo "Stopped only: beta15 (14 to 15) | back14 (15 to 14 or interrupted switch recovery)"
        echo "Beta 14: selftest14 (switch simulations) | test14 (also FreeBSD smoke and staged round trip)"
        echo "Read-only: plan14 (13/14 preview) | check14 (running Beta 14)"
        echo "Stopped only: beta14 (13 to 14) | back13 (14 to 13 or interrupted switch recovery)"
        echo "Beta 13: selftest13 (switch simulations) | test13 (also FreeBSD smoke and staged round trip)"
        echo "Read-only: plan13 (12/13 preview) | check13 (running Beta 13)"
        echo "Stopped only: beta13 (12 to 13) | back12 (13 to 12 or interrupted switch recovery)"
        exit 0 ;;
esac
umask 077
python=/usr/local/bin/python3
if [ "$(uname -s)" != FreeBSD ]; then python=python3; fi
exec "$python" -I -S -B rust/beta/manage.py "$@"
