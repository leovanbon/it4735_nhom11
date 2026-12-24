"""Synchronize timetable fan windows with each online device."""
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

from backend.commands import deliver, queue_command, sync_status
from backend.planning import fan_windows, lead_seconds, predictions
from backend.storage import is_online, latest


def sync_schedule(store, room):
    now = time.time()
    with store.connection(room) as db:
        received, reading = latest(db, room)
        if not is_online(received, now) or 'mode' not in reading:
            return
        events = predictions(db, room.source, reading, int(now))
        for event in events:
            if event['override'] is None and 0 < event['start']-now <= 15*60:
                db.execute('INSERT OR IGNORE INTO plan_leads VALUES (?,?,?,?)',
                           (room.source, event['key'], event['start'], lead_seconds(reading)))
        db.execute('DELETE FROM plan_leads WHERE start<?', (now-86400,))
        db.execute('DELETE FROM plan_overrides WHERE expires<=?', (now,))
        windows = fan_windows(events, now)
        last = sync_status(db, room, now)
        observed = reading.get('schedule_revision', 0)
        if type(observed) is not int or not 0 <= observed < 2**53-1:
            observed = 0
        if last:
            value = last['value']
            same = windows == value['windows']
            if last['status'] == 'pending':
                return
            if same and last['status'] == 'applied' and (
                    observed == value['revision'] or received <= last['created']+5):
                return
            if same and last['status'] != 'applied' and now-last['created'] < 8:
                return
        version = max(int(now*1000), observed+1, last['value']['revision']+1 if last else 1)
        cmd = queue_command(db, room, 'schedule', {'revision': version, 'windows': windows}, now)
    deliver(store, room, cmd)


def scheduler(store, rooms):
    def safe_sync(room):
        try:
            sync_schedule(store, room)
        except (sqlite3.Error, ValueError) as error:
            print('Schedule sync:', room.id, error, flush=True)

    with ThreadPoolExecutor(max_workers=min(8, len(rooms))) as pool:
        while True:
            list(pool.map(safe_sync, rooms.values()))
            time.sleep(2)
