"""Measure the isolated local demo via MQTT and the dashboard's HTTP polling API."""

import argparse
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import URLError
from urllib.request import build_opener, HTTPCookieProcessor, Request

ROOT = Path(__file__).resolve().parents[1]
POLL_SECONDS = 1
STATE = '/api/state?room=room01'
ORIGIN = 'local_test_simulator'


def ports():
    with socket.socket() as web, socket.socket() as mqtt:
        web.bind(('127.0.0.1', 0))
        mqtt.bind(('127.0.0.1', 0))
        return web.getsockname()[1], mqtt.getsockname()[1]


class Demo:
    def __init__(self, url):
        self.url = url
        self.client = build_opener(HTTPCookieProcessor(CookieJar()))

    def request(self, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = Request(self.url+path, data=data, headers={'Content-Type': 'application/json'})
        with self.client.open(req, timeout=3) as answer:
            return json.load(answer)

    def until(self, predicate, seconds):
        deadline = time.monotonic()+seconds
        while time.monotonic() < deadline:
            state = self.request(STATE)
            if predicate(state):
                return state
            time.sleep(POLL_SECONDS)
        raise TimeoutError('The expected state was not observed before the deadline')

    def command(self, kind, value):
        started = time.monotonic()
        result = self.request('/api/commands?room=room01', {'type': kind, 'value': value})
        state = self.until(lambda state: any(c['id'] == result['id'] and c['status'] != 'pending'
                                            for c in state['commands']), 9)
        status = next(c['status'] for c in state['commands'] if c['id'] == result['id'])
        return {'seconds': round(time.monotonic()-started, 4), 'status': status}


def measure(demo):
    state = demo.until(lambda state: state['online'], 15)
    updates = []
    last = state['reading']['sample_id']
    for number in range(1, 21):
        state = demo.until(lambda state: state['online'] and state['reading']['sample_id'] != last, 12)
        last = state['reading']['sample_id']
        updates.append({
            'trial': number, 'source_timestamp': state['reading']['measured_at'],
            'seconds': round(time.time()-state['reading']['measured_at'], 4),
        })
    if demo.command('mode', 'manual')['status'] != 'applied':
        raise RuntimeError('Simulator did not confirm manual mode')
    commands = []
    for number in range(1, 11):
        on = number % 2 == 1
        commands.append({'trial': number, 'fan_on': on, **demo.command('fan', on)})
    if demo.command('scenario', 'offline')['status'] != 'applied':
        raise RuntimeError('Simulator did not confirm the offline scenario')
    state = demo.until(lambda state: not state['online'], 22)
    offline = round(state['server_time']-state['last_received'], 4)
    recovered = demo.until(lambda state: state['online'], 24)
    return {
        'data_origin': ORIGIN, 'poll_seconds': POLL_SECONDS, 'update_trials': updates,
        'ack_trials': commands, 'offline_from_last_received_s': offline,
        'resumed_gap_s': round(recovered['last_received']-state['last_received'], 4),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    web, mqtt = ports()
    demo = Demo(f'http://127.0.0.1:{web}')
    with TemporaryDirectory(prefix='iot-g11-report-') as directory:
        log_path = Path(directory)/'demo.log'
        with log_path.open('w') as log:
            run = subprocess.Popen(
                [sys.executable, 'run.py', '--web-port', str(web), '--mqtt-port', str(mqtt)],
                cwd=ROOT, env={**os.environ, 'DATA_DIR': directory}, stdout=log, stderr=log,
            )
            try:
                deadline = time.monotonic()+15
                while True:
                    try:
                        demo.request('/api/login', {'username': 'quanly', 'password': 'quanly-demo'})
                        break
                    except URLError:
                        if run.poll() is not None or time.monotonic() >= deadline:
                            raise RuntimeError(log_path.read_text()[-5000:])
                        time.sleep(0.2)
                result = measure(demo)
            finally:
                run.terminate()
                run.wait(timeout=20)
    args.output.write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__':
    main()
