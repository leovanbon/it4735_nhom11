import math
import json
import os
import subprocess

HOST = os.getenv('MQTT_HOST', '127.0.0.1')
PORT = os.getenv('MQTT_PORT', '18883')
BASE = 'g11'
ROOM_ID = os.getenv('IOT_ROOM_ID', 'room01')
MQTT_OPTIONS = ['-o', os.environ['MQTT_OPTIONS_FILE']] if os.getenv('MQTT_OPTIONS_FILE') else []
DEVICES = {'simulator': 'esp32-sim-01', 'hardware': 'esp32-room01-01'}
DEFAULTS = {'temp_on': 30, 'temp_off': 28, 'co2_on': 1000, 'co2_off': 800}
VACANCY_DEFAULTS = {'vacant_temp_on': 35, 'vacant_temp_off': 33, 'vacancy_seconds': 120}
WINDOW_LIMIT = 32

def publish(topic, payload, room=ROOM_ID):
    subprocess.run(['mosquitto_pub', *MQTT_OPTIONS, '-h', HOST, '-p', PORT, '-q', '1', '-t', f'{BASE}/{room}/{topic}',
                    '-m', json.dumps(payload, separators=(',', ':'))], check=True, timeout=3,
                   stdout=subprocess.DEVNULL)

def subscribe(topic, *additional_topics, room=ROOM_ID, output_format=None):
    args = ['mosquitto_sub', *MQTT_OPTIONS, '-R', '-h', HOST, '-p', PORT, '-q', '1']
    args.extend(['-F', output_format] if output_format else ['-v'])
    for name in (topic, *additional_topics):
        args.extend(['-t', f'{BASE}/{room}/{name}'])
    return subprocess.Popen(args, stdout=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')

def validate_config(config):
    extra = {'temp_alarm': (-40, 80), 'co2_alarm': (0, 5000), 'humidity_alarm': (0, 100)}
    if not isinstance(config, dict) or not DEFAULTS.keys() <= config.keys() <= DEFAULTS.keys() | extra.keys() | VACANCY_DEFAULTS.keys():
        raise ValueError('Cần đủ bốn ngưỡng điều khiển')
    if any(type(v) not in (float, int) for v in config.values()):
        raise ValueError('Ngưỡng phải là số')
    if not (-40 <= config['temp_off'] < config['temp_on'] <= 80 and
            0 <= config['co2_off'] < config['co2_on'] <= 5000):
        raise ValueError('Ngưỡng tắt phải nhỏ hơn ngưỡng bật')
    if any(not low <= config[key] <= high for key, (low, high) in extra.items() if key in config):
        raise ValueError('Ngưỡng cảnh báo ngoài dải đo')
    if VACANCY_DEFAULTS.keys() & config.keys():
        if not VACANCY_DEFAULTS.keys() <= config.keys():
            raise ValueError('Cần đủ ngưỡng phòng trống và thời gian chờ')
        if not (config['temp_off'] <= config['vacant_temp_off'] < config['vacant_temp_on'] <= 80
                and config['temp_on'] <= config['vacant_temp_on']):
            raise ValueError('Ngưỡng phòng trống phải cao hơn hoặc bằng ngưỡng có người và ngưỡng tắt phải nhỏ hơn ngưỡng bật')
        if type(config['vacancy_seconds']) is not int or not 5 <= config['vacancy_seconds'] <= 1800:
            raise ValueError('Thời gian chờ phải từ 5 đến 1800 giây')
    return config

def profile_config(values, previous=VACANCY_DEFAULTS):
    config = validate_config(values).copy()
    if 'vacancy_seconds' not in config:
        config.update(vacant_temp_on=max(previous['vacant_temp_on'], config['temp_on']),
                      vacant_temp_off=max(previous['vacant_temp_off'], config['temp_off']),
                      vacancy_seconds=previous['vacancy_seconds'])
    return config

class FanController:
    def __init__(self, now):
        self.last_detection = now
        self.thermal = self.air = False
        self.profile = 'occupied'
        self.remaining = 0

    def update(self, now, detected, temperature, co2, config):
        if detected:
            self.last_detection = now
        left = config['vacancy_seconds'] - (now - self.last_detection)
        self.remaining = 0 if detected else max(0, math.ceil(left))
        self.profile = 'vacant' if left <= 0 else 'occupied'
        prefix = 'vacant_' if self.profile == 'vacant' else ''
        if temperature is not None:
            if temperature > config[prefix+'temp_on']:
                self.thermal = True
            elif temperature < config[prefix+'temp_off']:
                self.thermal = False
        if co2 is not None:
            if co2 > config['co2_on']:
                self.air = True
            elif co2 < config['co2_off']:
                self.air = False

    def output(self, scheduled, manual=None):
        if manual is not None:
            return manual, 'manual'
        if self.air:
            return True, 'co2'
        if self.thermal:
            return True, 'temperature'
        return (True, 'schedule') if scheduled else (False, 'idle')

# Legacy baseline for the archived simulation only.
def automatic(fan, temperature, co2, config):
    if ((temperature is not None and temperature > config['temp_on']) or
            (co2 is not None and co2 > config['co2_on'])):
        return True
    if temperature is not None and co2 is not None:
        if temperature < config['temp_off'] and co2 < config['co2_off']:
            return False
    return fan

def alarm(temperature, humidity, co2, config):
    return any(value is not None and value > limit for value, limit in (
        (temperature, config.get('temp_alarm', config['temp_on'])),
        (humidity, config.get('humidity_alarm', 80)),
        (co2, config.get('co2_alarm', config['co2_on'])),
    ))

def validate_schedule(schedule):
    if not isinstance(schedule, dict) or type(schedule.get('revision')) is not int:
        raise ValueError('Phiên bản lịch không hợp lệ')
    windows = schedule.get('windows')
    if not 0 < schedule['revision'] < 2**53 or not isinstance(windows, list) or len(windows) > WINDOW_LIMIT:
        raise ValueError('Lịch quạt không hợp lệ')
    last_end = 0
    for window in windows:
        if (not isinstance(window, list) or len(window) != 2 or
                any(type(value) is not int for value in window) or
                not last_end <= window[0] < window[1] < 2**53 or window[0] <= 0):
            raise ValueError('Khung giờ quạt không hợp lệ')
        last_end = window[1]
    return schedule
