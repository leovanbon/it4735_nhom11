"""Generate the reproducible classroom and SQLite workloads used in the report."""

import argparse
from contextlib import contextmanager
import csv
from datetime import datetime
import gzip
import json
import math
from pathlib import Path
import random
import sqlite3
from statistics import median
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.access import Room
from backend.planning import DAY, SCHEMA, lead_seconds, predictions
from backend.storage import RoomStorage, encode
from common import DEFAULTS, automatic
from profile_measurements import ZONE, iso

DT = 5
SIMULATED = 'synthetic'
START_OF_WEEK = int(datetime(2026, 2, 2, tzinfo=ZONE).timestamp())
VOLUME = 180
OUTDOOR_PPM = 420
EMISSION_L_S = 0.0045
OFF_ACH = 0.5
CONCENTRATION_LIMIT = DEFAULTS['co2_on']
VENTILATION = {'tuan_hoan': OFF_ACH, 'trao_doi_thap': 2, 'trao_doi_vua': 3.5, 'trao_doi_cao': 5}
CLASS_SIZE = (20, 35, 50)
SEEDS = tuple(range(473501, 473506))
POLICIES = ('nguong', 'nguong_va_thong_gio_truoc')
PLANNED_START = 30*60
DURATION = 120*60
MEASUREMENTS = ('temperature', 'humidity', 'co2')


def write_csv(path, rows):
    rows = iter(rows)
    first = next(rows)
    with (gzip.open(path, 'wt', encoding='utf-8', newline='') if path.suffix == '.gz'
          else path.open('w', encoding='utf-8-sig', newline='')) as file:
        writer = csv.DictWriter(file, first.keys())
        writer.writeheader()
        writer.writerow(first)
        writer.writerows(rows)


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def calibration(profile):
    scales = {
        key: max(floor, profile['adjacent_abs_delta'][key].get('p68', 0)/math.sqrt(2))
        for key, floor in zip(MEASUREMENTS, (0.05, 0.05, 0.5))
    }
    valid = profile['co2_statuses'].get('ok', 0)
    failures = profile['co2_statuses'].get('uart_error', 0)+profile['co2_statuses'].get('out_of_range', 0)
    return {'noise': scales, 'missing_co2_probability': failures/max(1, failures+valid),
            'temp_center_c': profile['metrics']['temperature']['p50'],
            'rh_center_pct': profile['metrics']['humidity']['p50'],
            'co2_p50': profile['metrics']['co2']['p50'], 'co2_p95': profile['metrics']['co2']['p95']}


def advance(co2, n_people, ach):
    # L/s/person -> m³/s/person; ACH -> m³/s of outdoor air.
    outdoor_flow = ach*VOLUME/3600
    emission = n_people*EMISSION_L_S/1000
    equilibrium = OUTDOOR_PPM+1e6*emission/outdoor_flow
    return equilibrium+(co2-equilibrium)*math.exp(-outdoor_flow*DT/VOLUME)


def noise_and_arrival(cal, people, seed):
    rng = random.Random(seed)
    jitter = (-8, -3, 0, 6, 12)[seed-SEEDS[0]]*60
    arrival = PLANNED_START+jitter
    for elapsed in range(0, DURATION, DT):
        present = arrival <= elapsed < arrival+55*60
        age = max(0, elapsed-arrival)
        count = min(people, 1+people*age//120) if present else 0
        yield {
            'elapsed_s': elapsed, 'actual_start_s': arrival, 'people_synthetic': count,
            'temperature_c': round(cal['temp_center_c']+0.22*math.sin(elapsed/1200)
                                   +rng.gauss(0, cal['noise']['temperature']), 1),
            'humidity_pct': round(cal['rh_center_pct']+0.55*math.sin(elapsed/950)
                                  +rng.gauss(0, cal['noise']['humidity']), 1),
            'co2_noise': rng.gauss(0, cal['noise']['co2']),
            'co2_error': rng.random() < cal['missing_co2_probability'],
        }


@contextmanager
def trace_csv(path):
    with gzip.open(path, 'wt', encoding='utf-8', newline='') as file:
        fields = ('data_origin', 'scenario', 'policy', 'seed', 'class_size', 'elapsed_s', 'planned_start_s',
                  'actual_start_s', 'people_synthetic', 'volume_m3', 'outdoor_co2_ppm', 'emission_l_s_person',
                  'ach', 'temperature_c', 'humidity_pct', 'co2_model_ppm', 'co2_sensor_ppm',
                  'co2_status', 'fan_on', 'scheduled_fan')
        writer = csv.DictWriter(file, fields)
        writer.writeheader()
        yield writer


def trajectory(writer, case, forcing, initial, policy):
    co2 = initial
    threshold_fan = False
    lead = lead_seconds({'co2': initial, 'temperature': forcing[0]['temperature_c']})
    actual_start = forcing[0]['actual_start_s']
    entry = None
    peak = peak_occupied = 0
    fan_s = fan_empty_s = high_s = high_occupied_s = 0
    for sample in forcing:
        t, people = sample['elapsed_s'], sample['people_synthetic']
        sensor = round(co2+sample['co2_noise'])
        status = 'uart_error' if sample['co2_error'] else 'ok' if 400 <= sensor <= 5000 else 'out_of_range'
        if status != 'ok':
            sensor = None
        threshold_fan = automatic(threshold_fan, sample['temperature_c'], sensor, DEFAULTS)
        scheduled = policy == POLICIES[1] and PLANNED_START-lead <= t < PLANNED_START
        fan = threshold_fan or scheduled
        ach = VENTILATION[case['scenario']] if fan else OFF_ACH
        if t == actual_start:
            entry = co2
        peak = max(peak, co2)
        if people:
            peak_occupied = max(peak_occupied, co2)
            high_occupied_s += DT*(co2 > CONCENTRATION_LIMIT)
        high_s += DT*(co2 > CONCENTRATION_LIMIT)
        fan_s += DT*fan
        fan_empty_s += DT*(fan and not people)
        writer.writerow({
            'data_origin': SIMULATED, 'policy': policy, **case,
            'elapsed_s': t, 'planned_start_s': PLANNED_START, 'actual_start_s': actual_start,
            'people_synthetic': people, 'volume_m3': VOLUME, 'outdoor_co2_ppm': OUTDOOR_PPM,
            'emission_l_s_person': EMISSION_L_S, 'ach': ach, 'temperature_c': sample['temperature_c'],
            'humidity_pct': sample['humidity_pct'], 'co2_model_ppm': round(co2, 3),
            'co2_sensor_ppm': sensor, 'co2_status': status, 'fan_on': int(fan), 'scheduled_fan': int(scheduled),
        })
        co2 = advance(co2, people, ach)
    return {
        'data_origin': SIMULATED, 'policy': policy, **case, 'ach_off': OFF_ACH,
        'ach_on': VENTILATION[case['scenario']], 'initial_co2_ppm': round(initial, 2),
        'arrival_offset_min': (actual_start-PLANNED_START)/60, 'lead_min': lead/60 if policy == POLICIES[1] else 0,
        'entry_co2_ppm': round(entry, 2), 'peak_co2_ppm': round(peak, 2),
        'peak_occupied_co2_ppm': round(peak_occupied, 2), 'minutes_over_1000': round(high_s/60, 3),
        'occupied_minutes_over_1000': round(high_occupied_s/60, 3), 'fan_minutes': round(fan_s/60, 3),
        'fan_empty_minutes': round(fan_empty_s/60, 3),
    }


def ventilation_trials(cal, output):
    outcomes = []
    with trace_csv(output/'mo-phong-thong-gio.csv.gz') as writer:
        for scenario in VENTILATION:
            for people in CLASS_SIZE:
                for index, seed in enumerate(SEEDS):
                    forcing = list(noise_and_arrival(cal, people, seed))
                    weight = (0, .2, .4, .6, 1)[index]
                    initial = cal['co2_p50']+weight*(cal['co2_p95']-cal['co2_p50'])
                    case = {'scenario': scenario, 'seed': seed, 'class_size': people}
                    outcomes.extend(trajectory(writer, case, forcing, initial, policy) for policy in POLICIES)
    write_csv(output/'ket-qua-thong-gio.csv', outcomes)
    return outcomes


def classroom_day(midnight, weekday, rng):
    planned = []
    actual = []
    if weekday < 5:
        planned_hours = [(8, 9.5), (13.5, 15)]
        if weekday in (0, 2, 4):
            planned_hours.append((10, 11.5))
        for first, last in planned_hours:
            start, end = midnight+int(first*3600), midnight+int(last*3600)
            planned.append((start, end))
            if rng.random() >= 0.1:
                start += rng.choice((-10, -5, 0, 0, 0, 5, 10, 15))*60
                end += rng.choice((-15, -5, 0, 0, 5))*60
                actual.append((start, end))
        if weekday in (1, 3) and rng.random() < 0.90:
            actual.append((midnight+16*3600, midnight+17*3600))
        if rng.random() < 0.18:
            actual.append((midnight+12*3600, midnight+12*3600+25*60))
    return planned, actual


def overlap(events, slot):
    return min(SLOT, sum(max(0, min(end, slot+SLOT)-max(start, slot)) for start, end in events))


def score(rows, key):
    tp = sum(row['actual_occupied'] and row[key] for row in rows)
    tn = sum(not row['actual_occupied'] and not row[key] for row in rows)
    fp = sum(not row['actual_occupied'] and row[key] for row in rows)
    fn = len(rows)-tp-tn-fp
    return {
        'data_origin': SIMULATED, 'method': key, 'slots': len(rows), 'tp': tp, 'tn': tn, 'fp': fp, 'fn': fn,
        'accuracy': round((tp+tn)/len(rows), 4), 'precision': round(tp/max(1, tp+fp), 4),
        'recall': round(tp/max(1, tp+fn), 4), 'f1': round(2*tp/max(1, 2*tp+fp+fn), 4),
    }


# Reproduce the retired history-based benchmark without adding it to live planning.
SLOT = 1800
HISTORY_DAYS = 28
ROOM_ZONE = ZONE

def historical_slots(db, source, now):
    ratios = {}
    midnight = (now + 7*3600)//DAY*DAY - 7*3600
    rows = db.execute('SELECT * FROM presence WHERE source=? AND slot>=? AND slot<? AND samples>=12',
                      (source, now-HISTORY_DAYS*DAY, midnight))
    for row in rows:
        local = datetime.fromtimestamp(row['slot'], ROOM_ZONE)
        key = (local.weekday(), local.hour, local.minute)
        ratios.setdefault(key, []).append(row['occupied']/row['samples'])
    return {key: sum(values)/len(values) for key, values in ratios.items() if len(values) >= 2}

def historical_baseline(db, source, now):
    classes = predictions(db, source, {}, now)
    candidates = list(classes)
    horizon = now + DAY
    ratios = historical_slots(db, source, now)
    for start in range(now//SLOT*SLOT, horizon+1, SLOT):
        end = start + SLOT
        local = datetime.fromtimestamp(start, ROOM_ZONE)
        ratio = ratios.get((local.weekday(), local.hour, local.minute), 0)
        if ratio < 0.65 or any(row['start'] < end and start < row['end'] for row in classes):
            continue
        candidates.append({'key': f'history-{start}', 'title': 'Hiện diện theo lịch sử',
                           'basis': 'history', 'confidence': round(ratio, 2), 'start': start, 'end': end})

    return candidates

def presence_trials(output):
    seed = 47359
    rng = random.Random(seed)
    mmwave_rng = random.Random(seed+1)
    rows = []
    with sqlite3.connect(':memory:') as db:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA + """
CREATE TABLE IF NOT EXISTS presence(
    source TEXT NOT NULL, slot INTEGER NOT NULL, samples INTEGER NOT NULL, occupied INTEGER NOT NULL,
    PRIMARY KEY(source, slot)
);
""")
        for index in range(8*7):
            midnight = START_OF_WEEK+index*DAY
            planned, actual = classroom_day(midnight, index % 7, rng)
            db.executemany('INSERT INTO timetable(title,start,end) VALUES (?,?,?)',
                           [('Lớp giả định', start, end) for start, end in planned])
            slots = range(midnight+7*3600, midnight+19*3600, SLOT)
            if index < 6*7:
                for slot in slots:
                    actual_ticks = overlap(actual, slot)//DT
                    detected = sum(mmwave_rng.random() >= 0.02 for _ in range(actual_ticks))
                    detected += sum(mmwave_rng.random() < 0.02 for _ in range(SLOT//DT-actual_ticks))
                    db.execute('INSERT INTO presence VALUES (?,?,?,?)',
                               ('simulator', slot, SLOT//DT, detected))
                continue
            predicted = [(p['start'], p['end']) for p in historical_baseline(db, 'simulator', midnight)]
            for slot in slots:
                rows.append({
                    'data_origin': SIMULATED, 'seed': seed, 'slot_start': iso(slot),
                    'actual_occupied': int(overlap(actual, slot) >= SLOT/2),
                    'timetable_only': int(overlap(planned, slot) > 0),
                    'timetable_and_history': int(overlap(predicted, slot) > 0),
                })
    write_csv(output/'du-doan-hien-dien-kiem-tra.csv', rows)
    return [score(rows, method) for method in ('timetable_only', 'timetable_and_history')]


def storage_trial(output, cal):
    room = Room('room01', 'Demo', 'Demo', 'simulator', 'synthetic-storage-01')
    count = 7*DAY//DT
    end = START_OF_WEEK+7*DAY
    path = output/'tai-sqlite-7-ngay.csv.gz'
    with TemporaryDirectory(prefix='iot-g11-sqlite-') as directory:
        store = RoomStorage(directory, {room.id: room})

        def readings():
            for index in range(count):
                timestamp = START_OF_WEEK+index*DT
                phase = 2*math.pi*(timestamp % DAY)/DAY
                temp = round(cal['temp_center_c']+math.sin(phase)*0.8, 1)
                rh = round(cal['rh_center_pct']-math.sin(phase)*2, 1)
                co2 = round(cal['co2_p50']+70*math.sin(phase))
                yield timestamp, temp, rh, co2

        with store.connection(room) as db:
            started = time.perf_counter()
            db.executemany('INSERT INTO readings(received,payload) VALUES (?,?)', (
                (ts, encode({'source': room.source, 'device_id': room.device_id, 'sample_id': str(index),
                             'temperature': temp, 'humidity': rh, 'co2': co2, 'data_origin': SIMULATED}))
                for index, (ts, temp, rh, co2) in enumerate(readings(), 1)
            ))
            db.commit()
            insert_s = time.perf_counter()-started
            persisted, first, last = db.execute('SELECT count(*),min(received),max(received) FROM readings').fetchone()
        timings = []
        for _ in range(5):
            started = time.perf_counter()
            points = store.history(room, 168, end)
            timings.append((time.perf_counter()-started)*1000)
        assert (persisted, first, last) == (count, START_OF_WEEK, end-DT)
        assert len(points) <= 600 and (points[0]['received'], points[-1]['received']) == (first, last)
        size = (Path(directory)/'room.sqlite').stat().st_size
    write_csv(path, (
        {'data_origin': SIMULATED, 'timestamp': iso(ts), 'temperature_c': t, 'humidity_pct': rh, 'co2_ppm': co2}
        for ts, t, rh, co2 in readings()
    ))
    return {
        'data_origin': 'local_storage_test_synthetic_input', 'records': persisted, 'step_s': DT,
        'start_inclusive': iso(first), 'last': iso(last), 'end_exclusive': iso(end), 'chart_points': len(points),
        'batch_insert_s': round(insert_s, 3), 'history_queries_ms': [round(dt, 2) for dt in timings],
        'median_history_ms': round(median(timings), 2), 'database_bytes': size,
    }


def offline_case(output):
    rows = []
    threshold_fan = False
    queued = 0
    for elapsed in range(0, 15*60, DT):
        connected = elapsed < 120 or elapsed >= 720
        co2 = 1200 if 360 <= elapsed < 480 else 900 if 480 <= elapsed < 540 else 700
        saved_window = 180 <= elapsed < 300
        threshold_fan = automatic(threshold_fan, 26, co2, DEFAULTS)
        replayed = queued if connected else 0
        queued = 0 if connected else queued+1
        rows.append({
            'data_origin': SIMULATED, 'elapsed_s': elapsed, 'network_up': int(connected), 'co2_ppm': co2,
            'saved_window_active': int(saved_window), 'threshold_fan': int(threshold_fan),
            'fan_on': int(threshold_fan or saved_window), 'queued_samples': queued, 'replayed_in_model': replayed,
        })
    write_csv(output/'kich-ban-offline-10-phut.csv', rows)
    return {'data_origin': SIMULATED, 'seconds_offline': 600,
            'max_queued_samples': max(r['queued_samples'] for r in rows),
            'replayed_samples': sum(r['replayed_in_model'] for r in rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    cal = calibration(json.loads(args.profile.read_text()))
    args.output.mkdir(parents=True, exist_ok=True)
    simulation = ventilation_trials(cal, args.output)
    presence = presence_trials(args.output)
    storage = storage_trial(args.output, cal)
    offline = offline_case(args.output)
    write_json(args.output/'ket-qua-chay.json', {
        'calibration': cal, 'ventilation_trials': len(simulation),
        'ventilation_rows': len(simulation)*DURATION//DT, 'presence': presence, 'storage': storage,
        'offline': offline,
        'parameters': {'step_s': DT, 'volume_m3': VOLUME, 'outside_ppm': OUTDOOR_PPM,
                       'l_s_person': EMISSION_L_S, 'ach_off': OFF_ACH, 'ach_on': VENTILATION,
                       'class_sizes': CLASS_SIZE, 'seeds': SEEDS},
    })


if __name__ == '__main__':
    main()
