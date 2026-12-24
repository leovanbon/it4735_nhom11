import json, os, socket, sqlite3, subprocess, sys, tempfile, time, unittest
from http.cookiejar import CookieJar
from urllib.request import build_opener, HTTPCookieProcessor, Request
from urllib.error import HTTPError
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from common import automatic, DEFAULTS, validate_config, profile_config, FanController
from backend.access import load_site, password_hash
from backend.planning import SCHEMA, DAY, fan_windows, predictions

class Rules(unittest.TestCase):
    def test_hysteresis_and_missing_sensor(self):
        self.assertTrue(automatic(False,26,1400,DEFAULTS))
        self.assertTrue(automatic(True,29,900,DEFAULTS))
        self.assertFalse(automatic(True,26,650,DEFAULTS))
        self.assertTrue(automatic(True,26,None,DEFAULTS))
        self.assertFalse(automatic(False,26,None,DEFAULTS))
    def test_occupancy_profiles(self):
        c = FanController(0)
        cfg = profile_config(DEFAULTS)
        for now, seen, temp, ppm, profile, reason in [
                (0, False, 32, 650, 'occupied', 'temperature'),
                (116, True, 32, 650, 'occupied', 'temperature'),
                (235, False, 32, 650, 'occupied', 'temperature'),
                (236, False, 32, 650, 'vacant', 'idle'),
                (237, False, 36, 650, 'vacant', 'temperature'),
                (238, False, 34, 1050, 'vacant', 'co2'),
                (239, False, 32, None, 'vacant', 'co2'),
                (240, False, 32, 900, 'vacant', 'co2'),
                (241, False, 32, 799, 'vacant', 'idle'),
                (242, True, 32, 650, 'occupied', 'temperature')]:
            c.update(now, seen, temp, ppm, cfg)
            self.assertEqual((c.profile, c.output(False)[1]), (profile, reason))
        self.assertEqual(c.output(True, False), (False, 'manual'))
        c.update(243, True, 27, 900, cfg)
        self.assertEqual(c.output(True), (True, 'schedule'))
        for change in ({'vacant_temp_off': 20}, {'vacant_temp_on': 32},
                       {'vacancy_seconds': 4}, {'vacancy_seconds': 1801}, {'vacancy_seconds': True}):
            with self.assertRaises(ValueError):
                validate_config({**cfg, **change})
        with self.assertRaises(ValueError):
            validate_config({**DEFAULTS, 'vacancy_seconds': 120})

    def test_bad_threshold(self):
        with self.assertRaises(ValueError): validate_config({**DEFAULTS,'co2_off':1100})

    def test_manager_scope_across_buildings(self):
        digest = password_hash('test-password-123')
        site = {
            'rooms': [
                {'id': 'a1', 'label': 'A1', 'building': 'A', 'source': 'hardware', 'device_id': 'esp-a1'},
                {'id': 'a2', 'label': 'A2', 'building': 'A', 'source': 'hardware', 'device_id': 'esp-a2'},
                {'id': 'b1', 'label': 'B1', 'building': 'B', 'source': 'hardware', 'device_id': 'esp-b1'},
            ],
            'users': {
                'manager': {'role': 'manager', 'buildings': ['A'], 'password_hash': digest},
                'lecturer': {'role': 'lecturer', 'rooms': ['a2'], 'password_hash': digest},
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory)/'site.json'
            config.write_text(json.dumps(site))
            rooms, users = load_site({'IOT_SITE_CONFIG': str(config)})
        self.assertEqual([key for key, room in rooms.items() if users['manager'].can_access(room)], ['a1', 'a2'])
        self.assertEqual([key for key, room in rooms.items() if users['lecturer'].can_access(room)], ['a2'])

    def test_prediction_and_hysteresis_with_independent_input(self):
        self.assertTrue(automatic(False, 32, None, DEFAULTS))
        self.assertTrue(automatic(False, None, 1400, DEFAULTS))
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        SLOT = 1800
        start = 1800000000 // SLOT * SLOT
        db.execute('CREATE TABLE presence(source,slot,samples,occupied)')
        for weeks in (1, 2):
            db.execute("INSERT INTO presence VALUES ('simulator', ?, 20, 16)", (start-7*DAY*weeks,))
        now = start-240
        events = predictions(db, 'simulator', {'co2': 1100}, now)
        self.assertEqual(events, [])
        db.execute('INSERT INTO timetable(title,start,end) VALUES (?,?,?)', ('Lớp A', start, start+SLOT))
        self.assertEqual(fan_windows(predictions(db, 'simulator', {'co2': 1100}, now), now),
                         [[start-900, start]])
        db.execute("INSERT INTO plan_overrides VALUES ('simulator','class-1',?,NULL,NULL)", (start+SLOT,))
        events = predictions(db, 'simulator', {}, now)
        self.assertEqual([item['basis'] for item in events], ['timetable'])
        self.assertEqual(fan_windows(events, now), [])

def free_ports():
    with socket.socket() as web, socket.socket() as mqtt:
        web.bind(('127.0.0.1', 0))
        mqtt.bind(('127.0.0.1', 0))
        return web.getsockname()[1], mqtt.getsockname()[1]

class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.temp = temp
        cls.addClassCleanup(temp.cleanup)
        path = Path(temp.name)/'run.log'
        log = path.open('w')
        cls.addClassCleanup(log.close)
        web, mqtt = free_ports()
        cls.url = f'http://127.0.0.1:{web}'
        cls.manager = build_opener(HTTPCookieProcessor(CookieJar()))
        cls.proc = subprocess.Popen(
            [sys.executable, 'run.py', '--web-port', str(web), '--mqtt-port', str(mqtt)],
            cwd=Path(__file__).resolve().parents[1], env={**os.environ, 'DATA_DIR': temp.name},
            stdout=log, stderr=log,
        )
        cls.addClassCleanup(cls.stop)
        signed_in = False
        for _ in range(100):
            try:
                if not signed_in:
                    cls.api('/api/login', 'POST', {'username': 'quanly', 'password': 'quanly-demo'})
                    signed_in = True
                if cls.get('/api/state')['online']:
                    return
            except HTTPError as error:
                error.close()
                raise
            except OSError:
                pass
            if cls.proc.poll() is not None:
                raise RuntimeError(path.read_text())
            time.sleep(.1)
        raise RuntimeError(path.read_text())

    @classmethod
    def stop(cls):
        if cls.proc.poll() is None:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)

    @classmethod
    def api(cls, path, method='GET', payload=None, client=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = Request(cls.url+path, data=data, method=method, headers={'Content-Type': 'application/json'})
        with (client or cls.manager).open(req, timeout=5) as response:
            return json.load(response)

    @classmethod
    def get(cls, path):
        return cls.api(path)

    @classmethod
    def send(cls, kind, value):
        return cls.api('/api/commands', 'POST', {'type': kind, 'value': value})

    def until(self,predicate,seconds=9):
        end=time.time()+seconds
        while time.time()<end:
            s=self.get('/api/state')
            if predicate(s):return s
            time.sleep(.2)
        self.fail('Timed out waiting for expected state')
    def test_managed_account_http(self):
        lecturer = build_opener(HTTPCookieProcessor(CookieJar()))
        data = {'username': 'lecturer@lab', 'password': 'fixture-password-123', 'rooms': ['room02']}
        created = self.api('/api/accounts', 'POST', data)
        self.assertEqual(created, {'username': 'lecturer@lab', 'rooms': ['room02'], 'enabled': True})
        self.assertIn(created, self.get('/api/accounts')['accounts'])
        self.api('/api/login', 'POST', {'username': data['username'], 'password': data['password']}, lecturer)
        self.assertEqual([room['id'] for room in self.api('/api/rooms', client=lecturer)['rooms']], ['room02'])
        with self.assertRaises(HTTPError) as error:
            self.api('/api/accounts', 'POST', data, lecturer)
        with error.exception as denied:
            self.assertEqual(denied.code, 403)
        self.api('/api/accounts/lecturer%40lab', 'PUT', {'rooms': ['room02'], 'enabled': False})
        with self.assertRaises(HTTPError) as error:
            self.api('/api/rooms', client=lecturer)
        with error.exception as denied:
            self.assertEqual(denied.code, 401)

    def test_full_flow(self):
        self.assertEqual(self.get('/api/state')['reading']['source'],'simulator')
        c=self.send('scenario','high')
        self.until(lambda s:any(x['id']==c['id'] and x['status']=='applied' for x in s['commands']))
        self.until(lambda s:s['reading']['fan'] and s['reading']['co2']>1000)
        self.send('scenario','normal');self.until(lambda s:not s['reading']['fan'])
        c=self.send('fan',True)
        self.until(lambda s:any(x['id']==c['id'] and x['status']=='rejected' for x in s['commands']))
        self.send('mode','manual');self.until(lambda s:s['reading']['mode']=='manual')
        self.send('fan',True);self.until(lambda s:s['reading']['fan'])
        self.send('scenario','sensor_error');self.until(lambda s:s['reading']['co2'] is None)
        with self.assertRaises(HTTPError) as error:self.send('config',{**DEFAULTS,'co2_off':1200})
        self.assertEqual(error.exception.code,400)
        error.exception.close()
        self.send('config',{**DEFAULTS,'temp_on':31})
        self.until(lambda s:s['reading']['config']['temp_on']==31)
        self.assertEqual(json.loads((Path(self.temp.name)/'simulator-config.json').read_text())['temp_on'],31)
        history = self.get('/api/history?hours=1')
        self.assertGreater(len(history), 0)
        timestamp = history[0]['received']
        zoomed = self.get(f'/api/history?start={timestamp-0.01}&end={timestamp}')
        self.assertEqual(zoomed[-1]['received'], timestamp)
        for query in ('start=1', 'start=NaN&end=2', 'start=2&end=1'):
            with self.assertRaises(HTTPError) as bad_range:
                self.get('/api/history?' + query)
            self.assertEqual(bad_range.exception.code, 400)
            bad_range.exception.close()
        self.send('scenario','offline');self.until(lambda s:not s['online'],seconds=18)
        self.until(lambda s:s['online'],seconds=18)

    def test_permissions_and_room_isolation(self):
        guest = build_opener(HTTPCookieProcessor(CookieJar()))
        lecturer = build_opener(HTTPCookieProcessor(CookieJar()))
        self.assertEqual({room['id'] for room in self.get('/api/rooms')['rooms']}, {'room01', 'room02'})
        for path in ('/api/rooms', '/api/state', '/api/history', '/api/plan'):
            with self.assertRaises(HTTPError) as error:
                self.api(path, client=guest)
            self.assertEqual(error.exception.code, 401)
            error.exception.close()
        self.api('/api/login', 'POST', {'username': 'giangvien', 'password': 'giangvien-demo'}, lecturer)
        self.assertEqual([room['id'] for room in self.api('/api/rooms', client=lecturer)['rooms']], ['room01'])
        checks = [
            ('/api/state?room=room02', 'GET', None),
            ('/api/history?room=room02', 'GET', None),
            ('/api/plan?room=room02', 'GET', None),
            ('/api/commands?room=room02', 'POST', {'type': 'fan', 'value': True}),
            ('/api/commands?room=room01', 'POST', {'type': 'config', 'value': DEFAULTS}),
            ('/api/timetable?room=room01', 'POST', {}),
            ('/api/plan/class-1?room=room01', 'PUT', {'action': 'cancel'}),
        ]
        for path, method, data in checks:
            with self.assertRaises(HTTPError) as error:
                self.api(path, method, data, lecturer)
            self.assertEqual(error.exception.code, 403)
            error.exception.close()
        for kind, data in [('mode', 'manual'), ('fan', True)]:
            command = self.api('/api/commands?room=room01', 'POST', {'type': kind, 'value': data}, lecturer)
            self.until(lambda s: any(c['id'] == command['id'] and c['status'] == 'applied' for c in s['commands']))
        self.until(lambda s: s['reading']['fan'])
        self.assertFalse(self.get('/api/state?room=room02')['reading']['fan'])
        self.api('/api/logout', 'POST', {}, lecturer)
        with self.assertRaises(HTTPError) as error:
            self.api('/api/state', client=lecturer)
        self.assertEqual(error.exception.code, 401)
        error.exception.close()

    def test_schedule_edit_execute_cancel_restore_and_delete(self):
        room = '?room=room02'
        now = int(time.time())
        course = {'title': 'Tiết thử nghiệm', 'start': now+120, 'end': now+300}
        item = self.api('/api/timetable'+room, 'POST', course)
        timetable_path = f"/api/timetable/{item['id']}" + room
        key = f"class-{item['id']}"
        plan_path = '/api/plan/' + key + room
        course['title'] += ' đã sửa'
        self.api(timetable_path, 'PUT', course)
        self.assertEqual(self.get('/api/plan'+room)['timetable'][0]['title'], course['title'])
        self.assertEqual(self.get('/api/plan?room=room01')['timetable'], [])

        def await_plan(windows):
            return self.until(lambda _: bool(
                (plan := self.get('/api/plan'+room))['sync']
                and plan['sync']['status'] == 'applied' and plan['sync']['value']['windows'] == windows
            ), seconds=12)

        await_plan([[now-180, now+120]])
        self.until(lambda _: self.get('/api/state'+room)['reading']['fan'])
        self.api(plan_path, 'PUT', {'action': 'cancel'})
        await_plan([])
        self.until(lambda _: not self.get('/api/state'+room)['reading']['fan'])
        self.api(plan_path, 'PUT', {'action': 'restore'})
        await_plan([[now-180, now+120]])
        custom = [now-30, now+90]
        self.api(plan_path, 'PUT', dict(action='custom', start=custom[0], end=custom[1]))
        await_plan([custom])
        saved = Path(self.temp.name)/'room02'/'simulator-schedule.json'
        self.assertEqual(json.loads(saved.read_text())['windows'], [custom])
        self.api(timetable_path, 'DELETE')
        await_plan([])
        self.assertEqual(self.get('/api/plan'+room)['timetable'], [])
