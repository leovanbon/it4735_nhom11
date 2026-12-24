import json
import math
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import DEFAULTS, DEVICES, ROOM_ID, alarm, FanController, profile_config, publish, subscribe, validate_schedule

DATA = Path(os.getenv('DATA_DIR', str(Path(__file__).resolve().parents[1]/'data')))
DATA.mkdir(parents=True, exist_ok=True)
ROOM_DATA = DATA if ROOM_ID == 'room01' else DATA/ROOM_ID
ROOM_DATA.mkdir(exist_ok=True)
CONFIG_FILE = ROOM_DATA/'simulator-config.json'
SCHEDULE_FILE = ROOM_DATA/'simulator-schedule.json'
DEVICE_ID = os.getenv('IOT_DEVICE_ID', DEVICES['simulator'])
IDENTITY = {'device_id': DEVICE_ID, 'source': 'simulator'}

def load(file, validate, default):
    try:
        return validate(json.loads(file.read_text()))
    except (OSError, ValueError, TypeError):
        return default

def save(file, value):
    tmp = file.with_suffix('.tmp')
    tmp.write_text(json.dumps(value))
    tmp.replace(file)

lock = threading.Lock()
config = load(CONFIG_FILE, profile_config, profile_config(DEFAULTS))
controller = FanController(time.monotonic())
schedule = load(SCHEDULE_FILE, validate_schedule, {'revision': 0, 'windows': []})
mode = 'auto'
manual_fan = occupied = False
scenario = 'normal'
offline_until = 0

def apply(command):
    global config, schedule, mode, manual_fan, scenario, occupied, offline_until
    if command['expires_at'] < time.time():
        raise ValueError('Lệnh hết hạn')
    kind, value = command['type'], command['value']
    if kind == 'mode' and value in ('auto', 'manual'):
        if value != mode:
            manual_fan = fan_state(time.time())[0]
            mode = value
    elif kind == 'fan' and type(value) is bool:
        if mode != 'manual':
            raise ValueError('Chuyển sang thủ công trước')
        manual_fan = value
    elif kind == 'config':
        config_value = profile_config(value, config)
        save(CONFIG_FILE, config_value)
        config = config_value
    elif kind == 'schedule':
        schedule_value = validate_schedule(value)
        if schedule_value['revision'] >= schedule['revision']:
            if schedule_value != schedule:
                save(SCHEDULE_FILE, schedule_value)
                schedule = schedule_value
        else:
            raise ValueError('Lịch đã cũ')
    elif kind == 'scenario' and value in ('normal', 'high', 'hot', 'sensor_error', 'offline', 'occupied', 'empty'):
        if value == 'offline':
            offline_until = time.monotonic()+25
        elif value in ('occupied', 'empty'):
            if occupied or value == 'occupied':
                controller.last_detection = time.monotonic()
            occupied = value == 'occupied'
        else:
            scenario = value
    else:
        raise ValueError('Lệnh không hợp lệ')

def send(topic, payload):
    try:
        publish(topic, payload)
    except (OSError, subprocess.SubprocessError) as error:
        print('MQTT offline:', error, flush=True)

def commands():
    while True:
        proc = subscribe('command')
        try:
            for line in proc.stdout:
                try:
                    command = json.loads(line.split(' ', 1)[1])
                except (ValueError, IndexError):
                    continue
                if (not isinstance(command, dict) or command.get('target', DEVICE_ID) != DEVICE_ID or
                        not isinstance(command.get('id'), str)):
                    continue
                ack = {**IDENTITY, 'id': command['id'], 'status': 'applied'}
                try:
                    with lock:
                        if time.monotonic() < offline_until:
                            continue
                        apply(command)
                except (ValueError, KeyError, TypeError, OSError) as error:
                    ack.update(status='rejected', error=str(error))
                send('ack', ack)
        finally:
            proc.terminate()
            proc.wait()
        time.sleep(2)

def fan_state(now):
    scheduled = any(start <= now < end for start, end in schedule['windows'])
    return controller.output(scheduled, manual_fan if mode == 'manual' else None)

threading.Thread(target=commands, daemon=True).start()
while True:
    with lock:
        now = time.time()
        high, error = scenario == 'high', scenario == 'sensor_error'
        temperature = round((32 if high or scenario == 'hot' else 26)+math.sin(now/15)*0.3, 1)
        co2 = None if error else round((1400 if high else 650)+math.sin(now/10)*20)
        tick = time.monotonic()
        controller.update(tick, occupied, temperature, co2, config)
        fan, reason = fan_state(now)
        payload = {**IDENTITY, 'sample_id': uuid.uuid4().hex, 'measured_at': now,
                   'temperature': temperature, 'humidity': 60, 'co2': co2, 'sensor_error': error,
                   'alarm': alarm(temperature, 60, co2, config), 'mode': mode, 'fan': fan,
                   'fan_reason': reason, 'profile': controller.profile, 'vacancy_remaining_s': controller.remaining,
                   'config': config, 'scenario': scenario, 'occupied': occupied,
                   'schedule_revision': schedule['revision']}
        online = time.monotonic() >= offline_until
    print(json.dumps(payload), flush=True)
    if online:
        send('telemetry', payload)
    time.sleep(5)
