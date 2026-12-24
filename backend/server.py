import ipaddress
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.access import SESSION_LIFETIME, Sessions, load_site, session_cookie
from backend.commands import deliver, queue_command, recent_commands, sync_status
from backend.planning import fan_windows, predictions, save_class, save_override
from backend.receiver import Receiver
from backend import firmware
from backend.scheduler import scheduler
from backend.storage import RoomStorage, is_online, latest
from common import validate_config

ROOT = Path(__file__).resolve().parents[1]
ROOMS, USERS = load_site()
SECURE_COOKIE = os.getenv('IOT_SECURE_COOKIE') == '1'
PUBLIC_ORIGIN = os.getenv('IOT_PUBLIC_ORIGIN')
TRUST_PROXY = os.getenv('IOT_TRUST_PROXY') == '1'
if SECURE_COOKIE and not os.getenv('IOT_SITE_CONFIG'):
    raise SystemExit('IOT_SITE_CONFIG is required with secure cookies')
STORE = RoomStorage(os.getenv('DATA_DIR', ROOT/'data'), ROOMS)
SESSIONS = Sessions(USERS, ROOMS, STORE.directory/'accounts.sqlite', secure=SECURE_COOKIE)
overview_cache = {}
overview_lock = threading.Lock()
for room in ROOMS.values():
    with STORE.connection(room) as db:
        overview_cache[room.id] = latest(db, room)

def record_latest(room, received, payload):
    with overview_lock:
        overview_cache[room.id] = (received, payload)

class Handler(BaseHTTPRequestHandler):
    def reply(self, data, status=200, cookie=None):
        body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            raise ValueError('Cần gửi dữ liệu JSON')
        size = int(self.headers.get('Content-Length', '0'))
        if not 0 < size <= 4096:
            raise ValueError('Kích thước dữ liệu không hợp lệ')
        payload = json.loads(self.rfile.read(size))
        if not isinstance(payload, dict):
            raise ValueError('Dữ liệu phải là một đối tượng JSON')
        return payload

    def user(self):
        return SESSIONS.authenticate(self.headers.get('Cookie', ''))

    def client_ip(self):
        if TRUST_PROXY and self.client_address[0] == '127.0.0.1':
            try:
                return str(ipaddress.ip_address(self.headers.get('X-Real-IP', '')))
            except ValueError:
                pass
        return self.client_address[0]

    def selected_room(self, user, url):
        ident = parse_qs(url.query).get('room', [None])[0]
        if ident is None:
            return next((room for room in ROOMS.values() if user.can_access(room)), None)
        room = ROOMS.get(ident)
        return room if room and user.can_access(room) else None

    def overview(self, user, now):
        rooms = []
        with overview_lock:
            snapshot = overview_cache.copy()
        for room in ROOMS.values():
            if not user.can_access(room):
                continue
            received, reading = snapshot[room.id]
            online = is_online(received, now)
            rooms.append({'id': room.id, 'label': room.label, 'building': room.building,
                          'source': room.source, 'online': online, 'last_received': received,
                          'reading': reading if online else None})
        return self.reply({'user': {'name': user.name, 'role': user.role}, 'rooms': rooms})

    def do_GET(self):
        url = urlparse(self.path)
        if url.path.startswith('/api/firmware/'):
            if not (SECURE_COOKIE and TRUST_PROXY and PUBLIC_ORIGIN and PUBLIC_ORIGIN.startswith('https://')
                    and self.client_address[0] == '127.0.0.1'):
                return self.reply({'error': 'Unavailable'}, 404)
            return firmware.serve(self, url.path.removeprefix('/api/firmware/'), ROOMS)
        if url.path in ('/', '/app.js', '/style.css'):
            name, mime = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
                          '/style.css': ('style.css', 'text/css')}[url.path]
            data = (ROOT/'web'/name).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', mime+'; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            return self.wfile.write(data)
        user = self.user()
        if not user:
            return self.reply({'error': 'Vui lòng đăng nhập'}, 401)
        now = time.time()
        if url.path == '/api/rooms':
            return self.overview(user, now)
        if url.path == '/api/accounts':
            try:
                return self.reply(SESSIONS.lecturers(user))
            except PermissionError as error:
                return self.reply({'error': str(error)}, 403)
        room = self.selected_room(user, url)
        if not room:
            return self.reply({'error': 'Bạn không có quyền truy cập phòng này'}, 403)
        if url.path == '/api/state':
            with STORE.connection(room) as db:
                received, reading = latest(db, room)
                cmds = recent_commands(db, room, user, now)
            return self.reply({'online': is_online(received, now), 'server_time': now, 'source': room.source,
                               'last_received': received, 'reading': reading, 'commands': cmds})
        if url.path == '/api/history':
            return self.history(room, url, now)
        if url.path == '/api/plan':
            with STORE.connection(room) as db:
                received, reading = latest(db, room)
                online = is_online(received, now)
                events = predictions(db, room.source, reading if online else {}, int(now))
                timetable = [dict(row) for row in db.execute('SELECT * FROM timetable WHERE end>? ORDER BY start,id',
                                                           (now-7*86400,))]
                occupied = reading.get('occupied') if online else None
                next_presence = int(now) if occupied else next((max(int(now), item['start']) for item in events), None)
                result = {'timetable': timetable, 'predictions': events, 'windows': fan_windows(events, now),
                          'occupied': occupied, 'next_presence': next_presence, 'sync': sync_status(db, room, now)}
            return self.reply(result)
        self.reply({'error': 'Không tìm thấy'}, 404)

    def history(self, room, url, now):
        params = parse_qs(url.query, keep_blank_values=True)
        try:
            if 'start' in params or 'end' in params:
                start = float(params.get('start', [''])[0])
                end = float(params.get('end', [''])[0])
                sampled = STORE.history_between(room, start, end, now)
            else:
                hours = float(params.get('hours', ['1'])[0] or '1')
                sampled = STORE.history(room, hours, now)
        except ValueError:
            return self.reply({'error': 'Khoảng thời gian không hợp lệ hoặc vượt quá 7 ngày'}, 400)
        return self.reply(sampled)

    def do_POST(self):
        self.mutate()

    def do_PUT(self):
        self.mutate()

    def do_DELETE(self):
        self.mutate()

    def mutate(self):
        url = urlparse(self.path)
        path = url.path
        origin = self.headers.get('Origin')
        if PUBLIC_ORIGIN and origin and origin != PUBLIC_ORIGIN:
            return self.reply({'error': 'Nguồn yêu cầu không hợp lệ'}, 403)
        try:
            if self.command == 'POST' and path == '/api/login':
                payload = self.body()
                token = SESSIONS.login(self.client_ip(), payload.get('username'), payload.get('password'))
                if not token:
                    return self.reply({'error': 'Đăng nhập thất bại. Kiểm tra tài khoản hoặc thử lại sau.'}, 401)
                SESSIONS.logout(self.headers.get('Cookie', ''))
                return self.reply({'status': 'ok'}, cookie=session_cookie(token, SESSION_LIFETIME, SECURE_COOKIE))
            if self.command == 'POST' and path == '/api/logout':
                self.body()
                SESSIONS.logout(self.headers.get('Cookie', ''))
                return self.reply({'status': 'ok'}, cookie=session_cookie('', 0, SECURE_COOKIE))
            user = self.user()
            if not user:
                return self.reply({'error': 'Vui lòng đăng nhập'}, 401)
            if self.command == 'POST' and path == '/api/accounts':
                payload = self.body()
                return self.reply(SESSIONS.save_lecturer(user, payload.get('username'), payload, create=True), 201)
            if self.command == 'PUT' and path.startswith('/api/accounts/'):
                name = unquote(path.rsplit('/', 1)[-1])
                return self.reply(SESSIONS.save_lecturer(user, name, self.body()))
            room = self.selected_room(user, url)
            if not room:
                return self.reply({'error': 'Bạn không có quyền truy cập phòng này'}, 403)
            if path == '/api/commands' and self.command == 'POST':
                return self.control(room, user, self.body())
            if user.role != 'manager':
                return self.reply({'error': 'Cần quyền quản lý tòa nhà'}, 403)
            if path == '/api/timetable' and self.command == 'POST':
                with STORE.connection(room) as db:
                    ident = save_class(db, self.body(), None)
                return self.reply({'id': ident}, 201)
            if path.startswith('/api/timetable/') and self.command in ('PUT', 'DELETE'):
                ident = int(path.rsplit('/', 1)[-1])
                if not 0 < ident <= 2**63-1:
                    raise LookupError('Không tìm thấy buổi học')
                with STORE.connection(room) as db:
                    if self.command == 'PUT':
                        save_class(db, self.body(), ident)
                    else:
                        deleted = db.execute('DELETE FROM timetable WHERE id=?', (ident,))
                        if deleted.rowcount == 0:
                            raise LookupError('Không tìm thấy buổi học')
                        db.execute('DELETE FROM plan_overrides WHERE key=?', (f'class-{ident}',))
                return self.reply({'id': ident})
            if path.startswith('/api/plan/') and self.command == 'PUT':
                key = path.rsplit('/', 1)[-1]
                payload = self.body()
                now = time.time()
                with STORE.connection(room) as db:
                    received, reading = latest(db, room)
                    events = predictions(db, room.source, reading if is_online(received, now) else {}, int(now))
                    event = next((event for event in events if event['key'] == key), None)
                    if event is None:
                        raise LookupError('Không tìm thấy lịch quạt')
                    save_override(db, room.source, event, payload)
                return self.reply({'key': key})
            self.reply({'error': 'Không tìm thấy'}, 404)
        except LookupError as error:
            self.reply({'error': str(error)}, 404)
        except PermissionError as error:
            self.reply({'error': str(error)}, 403)
        except FileExistsError as error:
            self.reply({'error': str(error)}, 409)
        except (ValueError, TypeError) as error:
            self.reply({'error': str(error)}, 400)

    def control(self, room, user, payload):
        kind, value = payload.get('type'), payload.get('value')
        if user.role != 'manager' and kind not in ('mode', 'fan'):
            return self.reply({'error': 'Cần quyền quản lý tòa nhà'}, 403)
        if kind == 'mode' and value not in ('auto', 'manual'):
            raise ValueError('Chế độ không hợp lệ')
        if kind == 'fan' and type(value) is not bool:
            raise ValueError('Trạng thái quạt không hợp lệ')
        if kind == 'config':
            validate_config(value)
        if kind == 'scenario' and (room.source != 'simulator' or
                value not in ('normal', 'high', 'hot', 'sensor_error', 'offline', 'occupied', 'empty')):
            raise ValueError('Kịch bản không hợp lệ')
        if kind not in ('mode', 'fan', 'config', 'scenario'):
            raise ValueError('Lệnh không hợp lệ')
        now = time.time()
        with STORE.connection(room) as db:
            received, reading = latest(db, room)
            if room.source == 'hardware' and (not is_online(received, now) or 'mode' not in reading):
                return self.reply({'error': 'ESP32 ngoại tuyến hoặc dùng firmware chỉ giám sát'}, 409)
            if kind == 'config' and 'vacancy_seconds' in value and (
                    not reading or 'vacancy_seconds' not in reading.get('config', {})):
                return self.reply({'error': 'Thiết bị chưa hỗ trợ hai bộ ngưỡng'}, 409)
            cmd = queue_command(db, room, kind, value, now, user.name)
        if not deliver(STORE, room, cmd):
            return self.reply({'id': cmd['id'], 'error': 'Không kết nối được broker'}, 503)
        return self.reply({'id': cmd['id'], 'status': 'pending'}, 202)

if __name__ == '__main__':
    receiver = Receiver(ROOMS, STORE, on_reading=record_latest)
    threading.Thread(target=receiver.run, daemon=True).start()
    threading.Thread(target=scheduler, args=(STORE, ROOMS), daemon=True).start()
    port = int(os.getenv('IOT_WEB_PORT', '8080'))
    print(f'Dashboard http://127.0.0.1:{port}', flush=True)
    ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()
