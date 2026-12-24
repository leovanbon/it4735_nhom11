import json
import logging
import os
import sqlite3
import subprocess
import time
from pathlib import Path

from backend.access import load_site
from backend.storage import MEASUREMENTS, OFFLINE_SECONDS, RETENTION_HOURS, RoomStorage
from common import BASE, subscribe, validate_config

MAX_PAYLOAD_BYTES = 4096
MAX_FRAME_CHARS = 32768
CLOCK_ALLOWANCE_SECONDS = 10
MAX_SAMPLE_AGE_SECONDS = RETENTION_HOURS * 3600
LOG = logging.getLogger(__name__)

def validate_reading(room, payload):
    if not MEASUREMENTS.keys() <= payload.keys():
        raise ValueError('Missing measurements')
    for key, (low, high) in MEASUREMENTS.items():
        value = payload[key]
        if value is not None and (type(value) not in (int, float) or not low <= value <= high):
            raise ValueError(f'Invalid {key}')
    if 'occupied' in payload and type(payload['occupied']) is not bool:
        raise ValueError('Invalid occupancy')
    if type(payload.get('sensor_error')) is not bool:
        raise ValueError('Invalid sensor state')
    if room.source == 'hardware':
        status = payload.get('co2_status')
        if (type(payload.get('occupied')) is not bool
                or status not in ('ok', 'warmup', 'uart_error', 'out_of_range')
                or (status == 'ok') != (payload['co2'] is not None)):
            raise ValueError('Invalid hardware reading')
    if room.source == 'simulator' or any(key in payload for key in ('mode', 'fan', 'config')):
        if (type(payload.get('fan')) is not bool or payload.get('mode') not in ('auto', 'manual')
                or type(payload.get('alarm')) is not bool):
            raise ValueError('Invalid control state')
        validate_config(payload.get('config'))

    if any(key in payload for key in ('profile', 'vacancy_remaining_s', 'fan_reason')):
        remaining = payload.get('vacancy_remaining_s')
        if (payload.get('profile') not in ('occupied', 'vacant')
                or payload.get('fan_reason') not in ('idle', 'temperature', 'co2', 'schedule', 'manual')
                or type(remaining) is not int or not 0 <= remaining <= 1800):
            raise ValueError('Invalid fan profile')

    sample_id = payload.get('sample_id')
    if sample_id is not None and (not isinstance(sample_id, str) or not 1 <= len(sample_id) <= 64):
        raise ValueError('Invalid sample ID')
    revision = payload.get('schedule_revision')
    if revision is not None and (type(revision) is not int or not 0 <= revision < 2**53):
        raise ValueError('Invalid schedule revision')

def observation_time(room, payload, received):
    measured = payload.get('measured_at')
    if measured is not None and (type(measured) not in (int, float) or not 0 <= measured < 253402300800):
        raise ValueError('Invalid measurement time')
    if 'sample_age_ms' not in payload and 'buffered' not in payload:
        return (measured is None or received-OFFLINE_SECONDS <= measured <= received+CLOCK_ALLOWANCE_SECONDS), None
    age = payload.get('sample_age_ms')
    buffered = payload.get('buffered')
    if (room.source != 'hardware' or not payload.get('sample_id')
            or type(age) is not int or not 0 <= age < MAX_SAMPLE_AGE_SECONDS * 1000
            or type(buffered) is not bool):
        raise ValueError('Invalid buffered sample timing')
    recorded = received - age / 1000
    if measured is not None and received-MAX_SAMPLE_AGE_SECONDS <= measured <= recorded+CLOCK_ALLOWANCE_SECONDS:
        recorded = min(recorded, measured)
    return True, recorded if buffered or received-recorded > OFFLINE_SECONDS else None

class Receiver:
    def __init__(self, rooms, storage, on_reading=None):
        self.rooms = rooms
        self.storage = storage
        self.on_reading = on_reading

    def accept(self, topic, body, received):
        if not isinstance(topic, str):
            raise ValueError('Invalid topic')
        parts = topic.split('/')
        if len(parts) != 3 or parts[0] != BASE or parts[2] not in ('telemetry', 'ack'):
            return False
        room = self.rooms.get(parts[1])
        if room is None:
            return False
        if not isinstance(body, str) or len(body.encode('utf-8')) > MAX_PAYLOAD_BYTES:
            raise ValueError('Invalid payload size')
        payload = json.loads(body)
        if (not isinstance(payload, dict) or payload.get('device_id') != room.device_id
                or payload.get('source') != room.source):
            raise ValueError('Device does not match its room and source')
        if parts[2] == 'ack':
            ident = payload.get('id')
            if (not isinstance(ident, str) or not 1 <= len(ident) <= 64
                    or payload.get('status') not in ('applied', 'rejected')
                    or ('error' in payload and not isinstance(payload['error'], str))):
                raise ValueError('Invalid acknowledgement')
            return self.storage.save_ack(room, payload)

        validate_reading(room, payload)
        accepted, observed = observation_time(room, payload, received)
        if not accepted:
            return False
        inserted = self.storage.save_reading(room, received, payload, observed)
        if inserted and observed is None and self.on_reading is not None:
            self.on_reading(room, received, payload)
        return inserted

    def accept_frame(self, line, received):
        frame = json.loads(line)
        if not isinstance(frame, dict):
            raise ValueError('Invalid MQTT envelope')
        if frame.get('retain'):
            return False
        return self.accept(frame.get('topic'), frame.get('payload'), received)

    def run(self):
        while True:
            try:
                with subscribe('telemetry', 'ack', room='+', output_format='%j') as process:
                    try:
                        self.read_frames(process.stdout)
                    finally:
                        if process.poll() is None:
                            process.terminate()
                        try:
                            process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
            except OSError as error:
                LOG.warning('MQTT subscriber unavailable: %s', error)
            time.sleep(2)

    def read_frames(self, stream):
        while line := stream.readline(MAX_FRAME_CHARS+1):
            if len(line) > MAX_FRAME_CHARS:
                while line and not line.endswith('\n'):
                    line = stream.readline(MAX_FRAME_CHARS+1)
                LOG.warning('Oversized MQTT envelope')
                continue
            try:
                self.accept_frame(line, time.time())
            except (ValueError, RecursionError) as error:
                LOG.warning('Ignored MQTT message: %s', error)
            except sqlite3.Error:
                LOG.exception('Could not persist MQTT message')

def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    rooms, _ = load_site()
    default_data = Path(__file__).resolve().parents[1]/'data'
    storage = RoomStorage(os.getenv('DATA_DIR', default_data), rooms)
    LOG.info('Listening for telemetry and acknowledgements for %d room(s)', len(rooms))
    try:
        Receiver(rooms, storage).run()
    except KeyboardInterrupt:
        pass

if __name__ == '__main__':
    main()
