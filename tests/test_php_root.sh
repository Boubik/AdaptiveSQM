#!/bin/sh
set -eu
for adapter in scripts/native_operating_save.php stage_shaper.php activate_shaper.php; do
    if php -d disable_functions=posix_geteuid "$adapter" --check-root; then
        echo 'unprivileged identity accepted' >&2
        exit 1
    fi
    sudo -n php -d disable_functions=posix_geteuid "$adapter" --check-root
    if sudo -n php -d disable_functions=posix_geteuid,proc_open "$adapter" --check-root; then
        echo 'missing identity accepted' >&2
        exit 1
    fi
done
