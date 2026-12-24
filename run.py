"""Run the local MQTT broker, backend and optional simulators."""
import argparse
import ipaddress
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.access import load_site

ROOT = Path(__file__).resolve().parent


def parse_args(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-simulator', action='store_true')
    parser.add_argument('--web-port', type=int, default=8080)
    parser.add_argument('--mqtt-port', type=int, default=18883)
    parser.add_argument('--site-config', type=Path, help='JSON with rooms, user accounts and permissions')
    parser.add_argument('--broker-config', type=Path, help='Use a Mosquitto control file with credentials and room ACLs')
    parser.add_argument('--esp32-lan', type=ipaddress.IPv4Address, metavar='LAPTOP_IP',
                        help='Listen on this local IPv4 address for the physical ESP32')
    args = parser.parse_args(argv)
    if not all(1 <= port <= 65535 for port in (args.web_port, args.mqtt_port)) or args.web_port == args.mqtt_port:
        parser.error('HTTP and MQTT ports must be different and between 1 and 65535')
    if args.esp32_lan and (not args.esp32_lan.is_private or args.esp32_lan.is_unspecified
                          or args.esp32_lan.is_loopback or args.esp32_lan.is_link_local):
        parser.error('--esp32-lan requires the laptop LAN IPv4 address')
    return args


def check_dependencies_and_ports(args):
    for executable in ('mosquitto', 'mosquitto_pub', 'mosquitto_sub'):
        if not shutil.which(executable):
            sys.exit(f'Missing {executable}')
    for port in (args.mqtt_port, args.web_port):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(('127.0.0.1', port))
            except OSError:
                sys.exit(f'Port {port} is already used')


def service_environment(args):
    mqtt_env = {**os.environ, 'MQTT_HOST': '127.0.0.1', 'MQTT_PORT': str(args.mqtt_port),
                'IOT_SOURCE': 'hardware' if args.esp32_lan else 'simulator',
                'IOT_WEB_PORT': str(args.web_port)}
    if args.site_config:
        mqtt_env['IOT_SITE_CONFIG'] = str(args.site_config.resolve())
    return mqtt_env


def broker_configuration(args, rooms, resources):
    broker_config = args.broker_config.resolve() if args.broker_config else ROOT / 'mosquitto.conf'
    if not args.broker_config and (args.esp32_lan or args.mqtt_port != 18883):
        temp_dir = Path(resources.enter_context(TemporaryDirectory()))
        config = broker_config.read_text().replace('listener 18883 ', f'listener {args.mqtt_port} ')
        if args.esp32_lan:
            acl_path = temp_dir / 'hardware.acl'
            acl_path.write_text(''.join(
                f'topic read g11/{room.id}/command\n'
                f'topic write g11/{room.id}/telemetry\n'
                f'topic write g11/{room.id}/ack\n'
                for room in rooms.values() if room.source == 'hardware'
            ))
            config = 'per_listener_settings true\n' + config
            config += f'\nlistener {args.mqtt_port} {args.esp32_lan}\nallow_anonymous true\nacl_file {acl_path}\n'
            print(f'ESP32 MQTT broker: {args.esp32_lan}:{args.mqtt_port}', flush=True)
        broker_config = temp_dir / 'mosquitto.conf'
        broker_config.write_text(config)
    return broker_config


def stop_services(children):
    for child in reversed(children):
        with suppress(ProcessLookupError):
            os.killpg(child.pid, signal.SIGTERM)
    for child in children:
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()


def run_services(args):
    check_dependencies_and_ports(args)
    env = service_environment(args)
    rooms, _ = load_site(env)
    with ExitStack() as resources:
        config = broker_configuration(args, rooms, resources)
        children = []
        resources.callback(stop_services, children)

        def start(command, environment):
            children.append(subprocess.Popen(
                command, cwd=ROOT, start_new_session=True, env=environment,
            ))

        start(['mosquitto', '-c', str(config)], None)
        time.sleep(0.5)
        start([sys.executable, 'backend/server.py'], env)
        if not args.no_simulator:
            for room in rooms.values():
                if room.source == 'simulator':
                    start([sys.executable, 'simulator/device.py'], {
                        **env, 'IOT_ROOM_ID': room.id, 'IOT_DEVICE_ID': room.device_id,
                    })
        while all(child.poll() is None for child in children):
            time.sleep(1)
        raise RuntimeError('A service stopped')


def main():
    args = parse_args()

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        run_services(args)
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
