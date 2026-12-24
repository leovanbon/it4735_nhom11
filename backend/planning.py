import time

from common import DEFAULTS, WINDOW_LIMIT

DAY = 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS timetable(
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS plan_overrides(
    source TEXT NOT NULL, key TEXT NOT NULL, expires INTEGER NOT NULL,
    start INTEGER, end INTEGER, PRIMARY KEY(source, key)
);
CREATE TABLE IF NOT EXISTS plan_leads(
    source TEXT NOT NULL, key TEXT NOT NULL, start INTEGER NOT NULL, seconds INTEGER NOT NULL,
    PRIMARY KEY(source, key, start)
);
CREATE TABLE IF NOT EXISTS schedule_commands(
    source TEXT NOT NULL, revision INTEGER NOT NULL, id TEXT NOT NULL,
    PRIMARY KEY(source, revision)
);
"""

def parse_time(value):
    if type(value) is not int or not 946684800 <= value <= 253402300799:
        raise ValueError('Ngày giờ không hợp lệ')
    return value

def save_class(db, payload, ident):
    title = payload.get('title')
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
        raise ValueError('Tên buổi học phải có từ 1 đến 100 ký tự')
    start, end = parse_time(payload.get('start')), parse_time(payload.get('end'))
    if not 0 < end - start <= DAY:
        raise ValueError('Buổi học phải kết thúc sau giờ bắt đầu và kéo dài tối đa 24 giờ')
    if ident is None:
        return db.execute('INSERT INTO timetable(title,start,end) VALUES (?,?,?)',
                          (title.strip(), start, end)).lastrowid
    updated = db.execute('UPDATE timetable SET title=?,start=?,end=? WHERE id=?',
                         (title.strip(), start, end, ident))
    if updated.rowcount == 0:
        raise LookupError('Không tìm thấy buổi học')
    db.execute('DELETE FROM plan_overrides WHERE key=?', (f'class-{ident}',))
    return ident

def lead_seconds(reading):
    config = reading.get('config') or DEFAULTS
    temp, co2 = reading.get('temperature'), reading.get('co2')
    if ((temp is not None and temp > config['temp_on']) or
            (co2 is not None and co2 > config['co2_on'])):
        return 15 * 60
    if ((temp is not None and temp > config['temp_off']) or
            (co2 is not None and co2 > config['co2_off'])):
        return 10 * 60
    return 5 * 60

def predictions(db, source, reading, now):
    """Keep the existing API field name for timetable windows only."""
    horizon = now + DAY
    classes = [dict(row) for row in db.execute(
        'SELECT * FROM timetable WHERE end>? AND start<=? ORDER BY start,id', (now, horizon))]
    candidates = [{'key': f"class-{row['id']}", 'title': row['title'], 'basis': 'timetable',
                   'start': row['start'], 'end': row['end']} for row in classes]
    overrides = {r['key']: r for r in db.execute(
        'SELECT * FROM plan_overrides WHERE source=? AND expires>?', (source, now))}
    cached_leads = {(r['key'], r['start']): r['seconds'] for r in db.execute(
        'SELECT * FROM plan_leads WHERE source=? AND start>?', (source, now-DAY))}
    lead = lead_seconds(reading)
    for candidate in candidates:
        key, start = candidate['key'], candidate['start']
        seconds = cached_leads.get((key, start), lead)
        candidate['fan_start'] = start - seconds
        candidate['fan_end'] = start
        candidate['override'] = None
        if key in overrides:
            override = overrides[key]
            candidate['override'] = 'cancelled' if override['start'] is None else 'custom'
            candidate['fan_start'], candidate['fan_end'] = override['start'], override['end']
    return sorted(candidates, key=lambda event: (event['start'], event['key']))

def save_override(db, source, event, payload):
    action = payload.get('action')
    if action == 'restore':
        db.execute('DELETE FROM plan_overrides WHERE source=? AND key=?', (source, event['key']))
        return
    start = end = None
    if action == 'custom':
        start, end = parse_time(payload.get('start')), parse_time(payload.get('end'))
        if not event['start'] - DAY <= start < end <= event['end'] or end-start > DAY:
            raise ValueError('Khung giờ quạt phải nằm trong khoảng từ 24 giờ trước buổi học đến khi buổi học kết thúc')
        if end <= time.time():
            raise ValueError('Khung giờ quạt đã kết thúc')
    elif action != 'cancel':
        raise ValueError('Thao tác lịch không hợp lệ')
    db.execute('INSERT OR REPLACE INTO plan_overrides VALUES (?,?,?,?,?)',
               (source, event['key'], event['end'], start, end))

def fan_windows(events, now):
    intervals = sorted((event['fan_start'], event['fan_end']) for event in events
                       if event['fan_end'] is not None and event['fan_end'] > now)
    windows = []
    for start, end in intervals:
        if windows and start <= windows[-1][1]:
            windows[-1][1] = max(end, windows[-1][1])
        else:
            windows.append([start, end])
    return windows[:WINDOW_LIMIT]
