#!/bin/sh
set -eu
name=${0##*/}
bundle=/opt/iot-g11/mqtt
if [ -f "$bundle/.ready" ]; then
    case "$(uname -m)" in
        x86_64) library_dir=x86_64-linux-gnu ;;
        aarch64) library_dir=aarch64-linux-gnu ;;
        *) exit 126 ;;
    esac
    export LD_LIBRARY_PATH="$bundle/usr/lib/$library_dir"
    if [ -x "$bundle/usr/sbin/$name" ]; then
        exec "$bundle/usr/sbin/$name" "$@"
    fi
    exec "$bundle/usr/bin/$name" "$@"
fi
if [ -x "/usr/sbin/$name" ]; then
    exec "/usr/sbin/$name" "$@"
fi
exec "/usr/bin/$name" "$@"
