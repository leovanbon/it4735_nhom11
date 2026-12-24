"""Read a project database and emit a report profile without individual readings."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from statistics import quantiles
import time

ZONE = timezone(timedelta(hours=7))
METRICS = ('temperature', 'humidity', 'co2')
SEQUENCE = re.compile(r'([0-9a-f]{8})-([0-9a-f]{8})')


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, ZONE).isoformat(timespec='seconds')


def summary(values):
    if not values:
        return {'n': 0}
    p = quantiles(values, n=100, method='inclusive') if len(values) > 1 else values * 99
    return {
        'n': len(values), 'min': round(min(values), 3), 'p05': round(p[4], 3),
        'p50': round(p[49], 3), 'p68': round(p[67], 3), 'p95': round(p[94], 3),
        'max': round(max(values), 3),
    }


def record(db, device):
    db.execute('BEGIN')
    stamp = time.time()
    has_observed = 'observed' in {row[1] for row in db.execute('PRAGMA table_info(readings)')}
    observed = 'observed' if has_observed else 'NULL'
    rows = [(received, backfill, json.loads(payload)) for received, backfill, payload in db.execute(f"""
        SELECT received, {observed}, payload FROM readings
        WHERE json_extract(payload, '$.source')='hardware'
          AND json_extract(payload, '$.device_id')=?
        ORDER BY coalesce({observed}, received), id
    """, (device,))]
    if not rows:
        raise ValueError('No measurements found for the selected hardware device')

    received, observed, payloads = zip(*rows)
    times = [arrival if captured is None else captured for arrival, captured, _ in rows]
    gaps = [b-a for a, b in zip(times, times[1:])]
    live_times = sorted(arrival for arrival, captured, _ in rows if captured is None)
    hours = defaultdict(list)
    for timestamp, payload in zip(times, payloads):
        hours[int(timestamp)//3600*3600].append(payload)
    by_hour = [
        {'hour': iso(hour), 'samples': len(bucket),
         **{metric: summary([p[metric] for p in bucket if p.get(metric) is not None])
            for metric in METRICS}}
        for hour, bucket in sorted(hours.items())
    ]

    sequences = defaultdict(set)
    for payload in payloads:
        match = SEQUENCE.fullmatch(payload.get('sample_id', ''))
        if match and type(payload.get('sample_age_ms')) is int:
            sequences[match[1]].add(int(match[2], 16))

    deltas = defaultdict(list)
    for gap, prev, current in zip(gaps, payloads, payloads[1:]):
        if not 4 <= gap <= 6:
            continue
        for metric in METRICS:
            if prev.get(metric) is not None and current.get(metric) is not None:
                deltas[metric].append(abs(current[metric]-prev[metric]))

    lag = [
        arrival-p['measured_at'] for arrival, capture, p in rows
        if capture is None and type(p.get('sample_age_ms')) is int and p['sample_age_ms'] <= 1000
        and type(p.get('measured_at')) in (int, float) and abs(arrival-p['measured_at']) <= 15
    ]
    changes = [
        {'type': kind or 'unknown', 'status': status, 'count': count}
        for kind, status, count in db.execute("""
            SELECT json_extract(payload, '$.type'), status, count(*)
            FROM commands WHERE json_extract(payload, '$.target')=? AND created BETWEEN ? AND ?
            GROUP BY 1,2 ORDER BY 1,2
        """, (device, times[0], max(received)))
    ]
    rejection_reasons = {
        reason: total for reason, total in db.execute("""
            SELECT CASE json_extract(response, '$.error')
                WHEN 'Waiting for NTP' THEN 'Waiting for NTP'
                WHEN 'Command expired or clock out of sync' THEN 'Command expired or clock out of sync'
                WHEN 'Old schedule' THEN 'Old schedule'
                WHEN 'Cannot save schedule' THEN 'Cannot save schedule'
                WHEN 'Invalid schedule' THEN 'Invalid schedule'
                ELSE 'other' END AS reason, count(*)
            FROM commands WHERE json_extract(payload, '$.target')=? AND status='rejected'
              AND created BETWEEN ? AND ? GROUP BY 1
        """, (device, times[0], max(received)))
    }
    return {
        'data_origin': 'measured', 'snapshot_at': iso(stamp), 'first_sample': iso(times[0]),
        'last_sample': iso(times[-1]), 'last_received': iso(max(received)), 'span_hours': (times[-1]-times[0])/3600,
        'samples': len(rows), 'samples_with_age': sum('sample_age_ms' in p for p in payloads),
        'all_three_valid': sum(all(p.get(metric) is not None for metric in METRICS) for p in payloads),
        'backfilled': sum(value is not None for value in observed),
        'modern_boots': len(sequences),
        'modern_sequence_expected': sum(max(s)-min(s)+1 for s in sequences.values()),
        'modern_sequence_received': sum(map(len, sequences.values())),
        'capture_interval_s': summary(gaps),
        'capture_gaps_over_15s': sum(gap > 15 for gap in gaps),
        'live_receipt_gaps_over_15s': sum(b-a > 15 for a, b in zip(live_times, live_times[1:])),
        'approx_capture_to_sqlite_s': summary(lag),
        'sensor_error_samples': sum(p.get('sensor_error') is True for p in payloads),
        'co2_statuses': dict(Counter(p.get('co2_status', 'unknown') for p in payloads)),
        'co2_above_1000': sum(p['co2'] > 1000 for p in payloads if p.get('co2') is not None),
        'temperature_below_0': sum(p['temperature'] < 0 for p in payloads if p.get('temperature') is not None),
        'presence_detected': sum(p.get('occupied') is True for p in payloads),
        'presence_reported': sum(type(p.get('occupied')) is bool for p in payloads),
        'metrics': {metric: summary([p[metric] for p in payloads if p.get(metric) is not None])
                    for metric in METRICS},
        'adjacent_abs_delta': {metric: summary(deltas[metric]) for metric in METRICS},
        'hours': by_hour, 'commands': changes, 'command_rejections': rejection_reasons,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('--device', default='esp32-room01-01')
    args = parser.parse_args()
    with closing(sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        print(json.dumps(record(db, args.device), ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == '__main__':
    main()
