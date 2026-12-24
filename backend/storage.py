import json
import math
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from backend.planning import SCHEMA as PLANNING_SCHEMA

MEASUREMENTS = {'temperature': (-40, 80), 'humidity': (0, 100), 'co2': (0, 5000)}
OFFLINE_SECONDS = 15
RETENTION_HOURS = 7 * 24
HISTORY_POINTS = 600

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS readings(id INTEGER PRIMARY KEY, received REAL, payload TEXT);
CREATE INDEX IF NOT EXISTS readings_time ON readings(received);
CREATE INDEX IF NOT EXISTS readings_device_time ON readings(
    json_extract(payload, '$.source'), json_extract(payload, '$.device_id'), received
);
CREATE UNIQUE INDEX IF NOT EXISTS reading_sample ON readings(
    json_extract(payload, '$.source'), json_extract(payload, '$.sample_id')
) WHERE json_extract(payload, '$.sample_id') IS NOT NULL;
CREATE TABLE IF NOT EXISTS commands(id TEXT PRIMARY KEY, created REAL, payload TEXT, status TEXT, response TEXT);
"""

def encode(payload):
    return json.dumps(payload, separators=(',', ':'), allow_nan=False)

def is_online(received, now):
    return received is not None and now-received < OFFLINE_SECONDS

def latest(db, room):
    row = db.execute("""
        SELECT received,payload FROM readings WHERE json_extract(payload, '$.source')=?
        AND json_extract(payload, '$.device_id')=? AND observed IS NULL
        ORDER BY received DESC, id DESC LIMIT 1
        """, (room.source, room.device_id)).fetchone()
    return (row['received'], json.loads(row['payload'])) if row else (None, None)

class RoomStorage:
    def __init__(self, directory, rooms):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.legacy_cleanup = {}
        for room in rooms.values():
            with self.connection(room) as db:
                db.executescript(SCHEMA + PLANNING_SCHEMA)
                db.execute('BEGIN IMMEDIATE')
                # Old installations may have slot counts. Preserve their original retention.
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='presence'").fetchone():
                    self.legacy_cleanup[room.id] = 0
                if not any(row['name'] == 'observed' for row in db.execute('PRAGMA table_info(readings)')):
                    db.execute('ALTER TABLE readings ADD COLUMN observed REAL')
                db.execute("""CREATE INDEX IF NOT EXISTS readings_observed_time
                    ON readings(coalesce(observed, received))""")

    @contextmanager
    def connection(self, room):
        file = 'room.sqlite' if room.id == 'room01' else f'room-{room.id}.sqlite'
        db = sqlite3.connect(self.directory/file, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def save_reading(self, room, received, payload, observed=None):
        with self.connection(room) as db:
            inserted = db.execute("""
                INSERT INTO readings(received,payload,observed) VALUES(?,?,?) ON CONFLICT DO NOTHING
                """, (received, encode(payload), observed)).rowcount
            if not inserted:
                return False
            if room.id in self.legacy_cleanup and received >= self.legacy_cleanup[room.id]:
                db.execute('DELETE FROM presence WHERE slot < ?', (received-28*86400,))
                self.legacy_cleanup[room.id] = received + 1800
            db.execute('DELETE FROM readings WHERE coalesce(observed, received) < ?',
                       (received-RETENTION_HOURS*3600,))
        return True

    def save_ack(self, room, payload):
        with self.connection(room) as db:
            updated = db.execute("""
                UPDATE commands SET status=?,response=? WHERE id=?
                  AND status IN ('pending','timeout','send_failed')
                  AND coalesce(json_extract(payload, '$.target'), 'esp32-sim-01')=?
                """, (payload['status'], encode(payload), payload['id'], room.device_id))
            return bool(updated.rowcount)

    def history(self, room, hours, now):
        if not math.isfinite(hours) or not 0 < hours <= RETENTION_HOURS:
            raise ValueError(f'hours phải trong khoảng 0..{RETENTION_HOURS}')
        return self.history_between(room, now-hours*3600, now, now)

    def history_between(self, room, start, end, now):
        if not (math.isfinite(start) and math.isfinite(end)
                and 0 <= start <= end <= now and end-start <= RETENTION_HOURS*3600):
            raise ValueError('Khoảng thời gian không hợp lệ hoặc vượt quá 7 ngày')
        start = max(start, now-RETENTION_HOURS*3600)
        if start > end:
            return []
        scope = """
            FROM readings WHERE coalesce(observed, received) BETWEEN ? AND ?
            AND json_extract(payload, '$.source')=? AND json_extract(payload, '$.device_id')=?
        """
        params = (start, end, room.source, room.device_id)
        sampled = []
        last_valid = dict.fromkeys(MEASUREMENTS)
        segments = dict.fromkeys((*MEASUREMENTS, 'occupied'), 0)
        previous_occupied = None
        last_occupied_at = None
        with self.connection(room) as db:
            db.execute('BEGIN')
            total = db.execute('SELECT count(*) ' + scope, params).fetchone()[0]
            step = max(1, math.ceil((total-1)/(HISTORY_POINTS-1)))
            query = 'SELECT coalesce(observed, received) AS recorded,payload ' + scope + ' ORDER BY recorded,id'
            for index, row in enumerate(db.execute(query, params)):
                recorded = row['recorded']
                payload = json.loads(row['payload'])
                for key in MEASUREMENTS:
                    previous = last_valid[key]
                    if payload.get(key) is None:
                        last_valid[key] = None
                    else:
                        if previous is None or recorded-previous > OFFLINE_SECONDS:
                            segments[key] += 1
                        last_valid[key] = recorded
                occupied = payload.get('occupied')
                if type(occupied) is bool:
                    if (last_occupied_at is None or recorded-last_occupied_at > OFFLINE_SECONDS
                            or occupied != previous_occupied):
                        segments['occupied'] += 1
                    last_occupied_at = recorded
                else:
                    last_occupied_at = None
                previous_occupied = occupied
                if index % step == 0 or index == total-1:
                    sampled.append({**payload, 'received': recorded, 'segments': segments.copy()})
        return sampled
