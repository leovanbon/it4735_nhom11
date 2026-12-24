import io
import json
import tempfile
import unittest

from backend.access import Room
from backend.receiver import MAX_FRAME_CHARS, Receiver
from backend.storage import RoomStorage, latest


class ReceiverStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.room = Room('room01', 'P101', 'A', 'hardware', 'esp32-room01-01')
        self.other_room = Room('room02', 'P102', 'A', 'hardware', 'esp32-room02-01')
        self.rooms = {room.id: room for room in (self.room, self.other_room)}
        self.store = RoomStorage(self.temp.name, self.rooms)
        self.accepted = []
        self.receiver = Receiver(self.rooms, self.store, on_reading=self.on_reading)
        self.now = 1800000000
        self.payload = {
            'device_id': self.room.device_id, 'source': self.room.source,
            'temperature': 26.3, 'humidity': 65, 'co2': 620, 'co2_status': 'ok',
            'occupied': True, 'sensor_error': False, 'sample_id': 'abc-1', 'measured_at': self.now,
        }

    def on_reading(self, room, received, payload):
        with self.store.connection(room) as db:
            self.accepted.append(latest(db, room))

    def frame(self, payload, retain=0):
        return json.dumps({'topic': 'g11/room01/telemetry',
                           'retain': retain, 'payload': json.dumps(payload, indent=2)}) + '\n'

    def test_persists_multiline_telemetry_once_and_reads_it_after_reopen(self):
        self.assertTrue(self.receiver.accept_frame(self.frame(self.payload), self.now))
        self.assertFalse(self.receiver.accept_frame(self.frame(self.payload), self.now+1))
        self.assertEqual(self.accepted, [(self.now, self.payload)])
        reopened = RoomStorage(self.temp.name, self.rooms)
        with reopened.connection(self.room) as db:
            self.assertEqual(latest(db, self.room), (self.now, self.payload))
            self.assertEqual(db.execute('SELECT count(*) FROM readings').fetchone()[0], 1)
        with reopened.connection(self.other_room) as db:
            self.assertEqual(latest(db, self.other_room), (None, None))

    def test_expire_old_presence_without_adding_counts(self):
        with self.store.connection(self.room) as db:
            db.execute('CREATE TABLE presence(slot INTEGER)')
            db.executemany('INSERT INTO presence VALUES(?)', [(self.now-29*86400,), (self.now,)])
        store = RoomStorage(self.temp.name, self.rooms)
        store.save_reading(self.room, self.now, self.payload)
        with store.connection(self.room) as db:
            self.assertEqual([row[0] for row in db.execute('SELECT slot FROM presence')], [self.now])

    def test_filters_invalid_retained_and_stale_samples(self):
        topic = 'g11/room01/telemetry'
        for invalid in (
            {**self.payload, 'source': 'simulator'},
            {**self.payload, 'device_id': self.other_room.device_id},
            {**self.payload, 'humidity': 110},
            {**self.payload, 'co2': None},
            {key: value for key, value in self.payload.items() if key != 'temperature'},
        ):
            with self.assertRaises(ValueError):
                self.receiver.accept(topic, json.dumps(invalid), self.now)
        self.assertFalse(self.receiver.accept_frame(self.frame(self.payload, retain=1), self.now))
        self.assertFalse(self.receiver.accept(topic, json.dumps(self.payload), self.now+20))
        self.assertFalse(self.receiver.accept('g11/unknown/telemetry', json.dumps(self.payload), self.now))
        with self.store.connection(self.room) as db:
            self.assertEqual(latest(db, self.room), (None, None))

    def test_skips_oversized_envelope_and_continues(self):
        valid = dict(self.payload, measured_at=None)
        stream = io.StringIO(' '*(MAX_FRAME_CHARS*2) + '\n' + self.frame(valid))
        with self.assertLogs('backend.receiver', level='WARNING'):
            self.receiver.read_frames(stream)
        self.assertEqual(len(self.accepted), 1)

    def test_replay_uses_capture_time_without_replacing_live_state(self):
        live = dict(self.payload, sample_age_ms=80, buffered=False)
        replay = dict(live, sample_id='abc-2', sample_age_ms=30500, buffered=True, measured_at=None)
        received = self.now + 2
        self.assertTrue(self.receiver.accept_frame(self.frame(replay), received))
        with self.store.connection(self.room) as db:
            self.assertEqual(latest(db, self.room), (None, None))
        self.assertTrue(self.receiver.accept_frame(self.frame(live), received))
        self.assertFalse(self.receiver.accept_frame(self.frame(replay), received + 1))
        self.assertEqual(self.accepted, [(received, live)])
        with self.store.connection(self.room) as db:
            stored = db.execute('SELECT received,observed FROM readings ORDER BY id').fetchone()
            self.assertEqual(tuple(stored), (received, received - 30.5))
        history = self.store.history(self.room, 1, received)
        self.assertEqual([(p['sample_id'], p['received']) for p in history],
                         [('abc-2', received - 30.5), ('abc-1', received)])

    def test_queued_delivery_uses_device_time_and_rejects_invalid_timing(self):
        queued = dict(self.payload, sample_age_ms=50, buffered=False, measured_at=self.now - 30)
        self.assertTrue(self.receiver.accept_frame(self.frame(queued), self.now))
        history = self.store.history(self.room, 1, self.now)
        self.assertEqual(history[0]['received'], self.now - 30)
        self.assertEqual(self.accepted, [])
        for invalid in ({'sample_age_ms': True}, {'buffered': 'true'}, {'measured_at': 10**400}):
            with self.assertRaises(ValueError):
                self.receiver.accept_frame(self.frame({**queued, **invalid}), self.now)

    def test_ack_updates_only_matching_command_once(self):
        with self.store.connection(self.room) as db:
            cmd = json.dumps({'target': self.room.device_id})
            db.execute('INSERT INTO commands VALUES(?,?,?,?,NULL)', ('123', self.now, cmd, 'pending'))
        topic = 'g11/room01/ack'
        ack = {'device_id': self.room.device_id, 'source': self.room.source, 'id': '123', 'status': 'applied'}
        self.assertFalse(self.receiver.accept(topic, json.dumps(dict(ack, id='124')), self.now))
        self.assertTrue(self.receiver.accept(topic, json.dumps(ack), self.now))
        self.assertFalse(self.receiver.accept(topic, json.dumps(dict(ack, status='rejected')), self.now))
        with self.store.connection(self.room) as db:
            result = db.execute('SELECT status,response FROM commands').fetchone()
            self.assertEqual((result['status'], json.loads(result['response'])), ('applied', ack))

    def test_reopens_legacy_database_and_limits_history_points(self):
        older = self.now-7*86400-1
        other = dict(self.payload, device_id='previous-esp32', sample_id='legacy-other')
        reading = {key: value for key, value in self.payload.items() if key != 'sample_id'}
        with self.store.connection(self.room) as db:
            db.execute('INSERT INTO readings(received,payload) VALUES(?,?)', (older, json.dumps(reading)))
            db.execute('INSERT INTO readings(received,payload) VALUES(?,?)', (self.now-3520, json.dumps(other)))
            db.executemany('INSERT INTO readings(received,payload) VALUES(?,?)',
                           ((self.now-3500+5*i, json.dumps(reading)) for i in range(700)))
        self.assertTrue(self.receiver.accept('g11/room01/telemetry', json.dumps(self.payload), self.now))
        with self.store.connection(self.room) as db:
            self.assertIsNone(db.execute('SELECT id FROM readings WHERE received=?', (older,)).fetchone())
        points = RoomStorage(self.temp.name, self.rooms).history(self.room, 1, self.now)
        self.assertLessEqual(len(points), 600)
        self.assertEqual(points[0]['received'], self.now-3500)
        self.assertEqual(points[-1]['received'], self.now)
        self.assertEqual(points[-1]['segments'], points[0]['segments'])
        window = RoomStorage(self.temp.name, self.rooms).history_between(
            self.room, self.now-3500, self.now-3485, self.now)
        self.assertEqual([point['received'] for point in window],
                         [self.now-3500, self.now-3495, self.now-3490, self.now-3485])

    def test_occupancy_history_preserves_hidden_transitions_and_gaps(self):
        start = self.now - 3500
        payload = {key: value for key, value in self.payload.items() if key != 'sample_id'}
        with self.store.connection(self.room) as db:
            db.executemany('INSERT INTO readings(received,payload) VALUES(?,?)', (
                (start + i*5, json.dumps({**payload, 'occupied': i != 1}))
                for i in range(610) if i not in (31, 32, 33)
            ))
        history = self.store.history(self.room, 1, self.now)
        before, after = history[:2]
        self.assertTrue(before['occupied'])
        self.assertTrue(after['occupied'])
        self.assertNotEqual(before['segments']['occupied'], after['segments']['occupied'])
        window = self.store.history_between(self.room, start, start+10, self.now)
        self.assertEqual([point['occupied'] for point in window], [True, False, True])
        gap = self.store.history_between(self.room, start+150, start+170, self.now)
        self.assertEqual(len(gap), 2)
        self.assertNotEqual(gap[0]['segments']['occupied'], gap[1]['segments']['occupied'])
