#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
source_dir=$(pwd)
project=$(realpath ../..)
domain=iot.handsomeinformaticsclub.xyz
enabled=/etc/nginx/sites-enabled/iot-g11
vhost=/etc/nginx/sites-available/iot-g11
listeners=/etc/mosquitto/iot-g11/listeners

install_web() {
    local template=$1
    local check
    check=$(mktemp)
    local had_config=false
    if [ -f "$vhost" ]; then
        had_config=true
        cp -p "$vhost" "$check"
    fi
    install -m 0644 "$template" "$vhost"
    if [ ! -e "$enabled" ]; then
        ln -s "$vhost" "$enabled"
    fi
    if ! nginx -t; then
        if "$had_config"; then
            install -m 0644 "$check" "$vhost"
        else
            unlink "$enabled"
        fi
        unlink "$check"
        return 1
    fi
    unlink "$check"
    systemctl reload nginx
}

isolated_broker() {
    local target=/opt/iot-g11/mqtt
    if [ -f "$target/.ready" ]; then
        return
    fi
    local packages
    packages=$(mktemp -d)
    chmod 0755 "$packages"
    install -d -m 0755 "$target"
    (
        trap 'rm -rf -- "$packages"' EXIT
        cd "$packages"
        apt-get download mosquitto mosquitto-clients libmosquitto1 libcjson1 libdlt2 libwebsockets19t64 libwrap0
        for package in *.deb; do
            dpkg-deb -x "$package" "$target"
        done
    )
    touch "$target/.ready"
}

stage() {
    local packages=()
    local new_mosquitto=false
    for package in python3 nginx mosquitto mosquitto-clients certbot ca-certificates; do
        if ! dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null | grep -qx installed; then
            packages+=("$package")
            if [ "$package" = mosquitto ]; then new_mosquitto=true; fi
        fi
    done
    if [ "${#packages[@]}" -gt 0 ]; then
        apt-get update
        if [ -n "$(dpkg --audit)" ]; then
            for package in "${packages[@]}"; do
                case "$package" in
                    mosquitto|mosquitto-clients) ;;
                    *) printf 'Package manager blocked and required package is missing: %s\n' "$package" >&2; return 1 ;;
                esac
            done
            isolated_broker
            new_mosquitto=false
        else
            DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${packages[@]}"
        fi
    fi
    if "$new_mosquitto"; then
        systemctl disable --now mosquitto.service
    fi
    if ! id iot-g11 >/dev/null 2>&1; then
        useradd --system --user-group --home-dir /var/lib/iot-g11 --shell /usr/sbin/nologin iot-g11
    fi

    if ! id mosquitto >/dev/null 2>&1; then
        useradd --system --user-group --home-dir /var/lib/mosquitto --shell /usr/sbin/nologin mosquitto
    fi
    install -d -m 0755 /opt/iot-g11/{backend,web,bin,simulator,deploy/ubuntu} /var/www/iot-g11-acme
    install -d -o root -g iot-g11 -m 0750 /etc/iot-g11 /etc/iot-g11/mqtt-client
    install -d -o root -g mosquitto -m 0750 /etc/mosquitto/iot-g11{,/listeners}
    if [ "$project" != /opt/iot-g11 ]; then
        install -m 0644 "$project/common.py" /opt/iot-g11/
        install -m 0644 "$project/simulator/device.py" /opt/iot-g11/simulator/
        install -m 0644 "$project"/backend/*.py /opt/iot-g11/backend/
        install -m 0644 "$project"/web/{index.html,app.js,style.css} /opt/iot-g11/web/
        find "$source_dir" -maxdepth 1 -type f -exec install -m 0644 -t /opt/iot-g11/deploy/ubuntu/ {} +
    fi
    install -m 0755 "$source_dir/mosquitto-wrapper.sh" /opt/iot-g11/bin/mosquitto-wrapper
    for utility in mosquitto mosquitto_pub mosquitto_sub mosquitto_passwd; do
        ln -sfn mosquitto-wrapper "/opt/iot-g11/bin/$utility"
    done
    PYTHONDONTWRITEBYTECODE=1 python3 /opt/iot-g11/deploy/ubuntu/provision.py
    chown mosquitto:mosquitto /etc/mosquitto/iot-g11/{backend,devices}.{passwd,acl}
    chmod 0400 /etc/mosquitto/iot-g11/{backend,devices}.{passwd,acl}
    install -o root -g mosquitto -m 0640 "$source_dir/mqtt-local.conf" /etc/mosquitto/iot-g11/mosquitto.conf
    install -m 0644 "$source_dir"/iot-g11{,-mqtt}.service /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --now iot-g11-mqtt.service iot-g11.service
    systemctl restart iot-g11.service

    if [ ! -e "$enabled" ]; then
        install_web "$source_dir/nginx-http.conf"
    fi
    systemctl is-active iot-g11-mqtt iot-g11 nginx
}

publish() {
    local lineage=/etc/letsencrypt/live/$domain
    certbot certonly --webroot --webroot-path /var/www/iot-g11-acme --cert-name "$domain" \
        -d "$domain" --keep-until-expiring --non-interactive --agree-tos --register-unsafely-without-email
    install -m 0755 "$source_dir/renew-cert.sh" /etc/letsencrypt/renewal-hooks/deploy/iot-g11
    RENEWED_LINEAGE="$lineage" /etc/letsencrypt/renewal-hooks/deploy/iot-g11
    install -o root -g mosquitto -m 0640 "$source_dir/mqtt-websocket.conf" "$listeners/esp32.conf"
    if ! systemctl restart iot-g11-mqtt; then
        mv "$listeners/esp32.conf" "$listeners/esp32.conf.disabled"
        systemctl restart iot-g11-mqtt
        return 1
    fi
    install_web "$source_dir/nginx-https.conf"
    systemctl is-active iot-g11-mqtt iot-g11 nginx
}

if [ "$(id -u)" -ne 0 ]; then
    printf '%s\n' 'Run this installer as root.' >&2
    exit 1
fi
case "${1:-}" in
    stage) stage ;;
    publish) publish ;;
    *) printf 'Usage: bash %s {stage|publish}\n' "$0" >&2; exit 2 ;;
esac
