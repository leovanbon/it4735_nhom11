#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
installer=./install.sh

mode=all
case "${1:-all}" in
    all) ;;
    --stage-only) mode=stage ;;
    --publish-only) mode=publish ;;
    *) printf 'Usage: sudo bash %s [all|--stage-only|--publish-only]\n' "$0" >&2; exit 2 ;;
esac

if [ "$(id -u)" -ne 0 ]; then
    printf '%s\n' 'Run this installer as root.' >&2
    exit 1
fi

if [ "$mode" != publish ]; then
    bash "$installer" stage
fi

if [ "$mode" != stage ]; then
    if ! bash "$installer" publish; then
        printf '%s\n' 'publish failed. The VPS keeps the staged HTTP-only state: backend and broker run, HTTPS and WSS are off.' >&2
        printf '%s\n' 'Check that the DNS A record for iot.handsomeinformaticsclub.xyz points at this VPS and that port 80 is reachable from the internet,' >&2
        printf '%s\n' 'then retry with: sudo bash /opt/iot-g11/deploy/ubuntu/install.sh publish' >&2
        exit 1
    fi
fi

printf '\nRebuild finished. Next steps:\n'
printf '  systemctl status iot-g11 iot-g11-mqtt nginx\n'
printf '  curl -I https://iot.handsomeinformaticsclub.xyz/\n'
printf '  Device credentials: /etc/iot-g11/bootstrap.json (root only).\n'
printf '  Configure wifi_config.h on the ESP32, then close every port except 80, 443 and 22.\n'
