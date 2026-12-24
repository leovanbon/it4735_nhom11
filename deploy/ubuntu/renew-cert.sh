#!/bin/sh
set -eu
domain=iot.handsomeinformaticsclub.xyz
case "${RENEWED_LINEAGE:-}" in
    */"$domain") ;;
    *) exit 0 ;;
esac
systemctl reload nginx
