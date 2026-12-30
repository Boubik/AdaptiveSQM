#!/bin/sh
# Use a separately pinned public key. Never unpack or execute the input.
set -eu
PATH=/bin:/usr/bin:/usr/local/bin
export PATH
[ "$#" -eq 4 ] || { echo 'Usage: verify_lab.sh archive signature ed25519-public.pem trusted-public-pem-sha256' >&2; exit 2; }
umask 077
key=$(mktemp /tmp/asqm-public.XXXXXXXX)
trap 'rm -f "$key"' EXIT
cat < "$3" > "$key"
actual=$(openssl dgst -sha256 -r < "$key")
[ "${actual%% *}" = "$4" ] || { echo 'Unexpected public key' >&2; exit 1; }
openssl pkeyutl -verify -rawin -pubin -inkey "$key" -sigfile "$2" -in "$1"
