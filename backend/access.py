import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from getpass import getpass
from http.cookies import CookieError, SimpleCookie
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import DEVICES

ROOM_ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,31}')
DEVICE_ID = re.compile(r'[a-zA-Z0-9_-]{1,48}')
USER_ID = re.compile(r'[a-zA-Z0-9_.@-]{1,80}')
SESSION_LIFETIME = 8 * 3600

@dataclass(frozen=True)
class Room:
    id: str
    label: str
    building: str
    source: str
    device_id: str

@dataclass(frozen=True)
class User:
    name: str
    role: str
    scope: frozenset
    password_hash: str
    enabled: bool = True

    def can_access(self, room):
        return (room.building if self.role == 'manager' else room.id) in self.scope

def digest(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32).hex()

def password_hash(password):
    salt = secrets.token_bytes(16)
    return salt.hex() + ':' + digest(password, salt)

def load_site(env=os.environ):
    config = env.get('IOT_SITE_CONFIG')
    if not config:
        source = env.get('IOT_SOURCE', 'simulator')
        rooms = [Room('room01', 'Phòng 101', 'Tòa A', source, DEVICES[source])]
        if source == 'simulator':
            rooms.append(Room('room02', 'Phòng 102', 'Tòa A', source, 'esp32-sim-02'))
        users = {
            'quanly': User('quanly', 'manager', frozenset({'Tòa A'}), password_hash('quanly-demo')),
            'giangvien': User('giangvien', 'lecturer', frozenset({'room01'}), password_hash('giangvien-demo')),
        }
        return {room.id: room for room in rooms}, users

    data = json.loads(Path(config).read_text())
    rooms = {}
    devices = set()
    for item in data['rooms']:
        room = Room(**item)
        if (not ROOM_ID.fullmatch(room.id) or not DEVICE_ID.fullmatch(room.device_id) or
                room.source not in DEVICES or not room.label.strip() or not room.building.strip() or
                room.id in rooms or room.device_id in devices):
            raise ValueError(f'Cấu hình phòng không hợp lệ: {room.id}')
        rooms[room.id] = room
        devices.add(room.device_id)
    buildings = {room.building for room in rooms.values()}
    users = {}
    for name, item in data['users'].items():
        role = item['role']
        if not USER_ID.fullmatch(name) or role not in ('manager', 'lecturer'):
            raise ValueError(f'Tài khoản không hợp lệ: {name}')
        scope = frozenset(item['buildings'] if role == 'manager' else item['rooms'])
        if not scope or not scope <= (buildings if role == 'manager' else rooms.keys()):
            raise ValueError(f'Phạm vi tài khoản không hợp lệ: {name}')
        hashed = item['password_hash']
        if not re.fullmatch(r'[a-f0-9]{32}:[a-f0-9]{64}', hashed):
            raise ValueError(f'Mật khẩu phải được băm bằng backend/access.py: {name}')
        users[name] = User(name, role, scope, hashed)
    if not rooms or not users:
        raise ValueError('Cần khai báo phòng và tài khoản')
    return rooms, users

class Sessions:
    def __init__(self, users, rooms, database, secure=False):
        self.users = users
        self.rooms = rooms
        self.database = database
        self.secure = secure
        self.dummy = password_hash(secrets.token_hex(32))
        self.attempts = {}
        self.lock = threading.Lock()
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS lecturers(
                    name TEXT PRIMARY KEY,
                    rooms TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1))
                );
                CREATE TABLE IF NOT EXISTS sessions(
                    token_hash TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    expires REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_user ON sessions(username);
                CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires);
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.database, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def account(self, db, name):
        configured = self.users.get(name)
        if configured and configured.role == 'manager':
            return configured
        stored = db.execute('SELECT * FROM lecturers WHERE name=?', (name,)).fetchone()
        if stored is None:
            return configured
        scope = frozenset(json.loads(stored['rooms'])) & self.rooms.keys()
        return User(name, 'lecturer', frozenset(scope), stored['password_hash'], bool(stored['enabled']))

    def login(self, ip, name, password):
        if (not isinstance(name, str) or not USER_ID.fullmatch(name) or
                not isinstance(password, str) or len(password) > 256):
            return None
        with self.connect() as db:
            user = self.account(db, name)
        key = (ip, name if user else None)
        now = time.monotonic()
        with self.lock:
            attempts, until = self.attempts.get(key, (0, 0))
            if attempts >= 15 and now < until:
                return None
            self.attempts = {key: value for key, value in self.attempts.items() if value[1] > now}
            self.attempts[key] = (attempts+1, until) if until > now else (1, now+60)
        salt, expected = (user.password_hash if user else self.dummy).split(':')
        try:
            valid = secrets.compare_digest(digest(password, bytes.fromhex(salt)), expected)
        except UnicodeError:
            return None
        if not valid or user is None or not user.enabled or not user.scope:
            return None
        token = secrets.token_urlsafe(32)
        issued = time.time()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if self.account(db, name) != user:
                return None
            db.execute('DELETE FROM sessions WHERE expires<=?', (issued,))
            db.execute('INSERT INTO sessions VALUES(?,?,?,?)',
                       (self.token_hash(token), name, self.fingerprint(user), issued+SESSION_LIFETIME))
        with self.lock:
            self.attempts.pop(key, None)
        return token

    @staticmethod
    def token_hash(value):
        return hashlib.sha256(value.encode()).hexdigest()

    @staticmethod
    def fingerprint(user):
        value = json.dumps((user.role, sorted(user.scope), user.password_hash), separators=(',', ':'))
        return hashlib.sha256(value.encode()).hexdigest()

    def cookie_hash(self, header):
        try:
            cookie = SimpleCookie(header).get(cookie_name(self.secure))
        except CookieError:
            return None
        if cookie is None or not re.fullmatch(r'[A-Za-z0-9_-]{43}', cookie.value):
            return None
        return self.token_hash(cookie.value)

    def authenticate(self, header):
        hashed = self.cookie_hash(header)
        if not hashed:
            return None
        with self.connect() as db:
            row = db.execute('SELECT username,fingerprint FROM sessions WHERE token_hash=? AND expires>?',
                             (hashed, time.time())).fetchone()
            user = self.account(db, row['username']) if row else None
        if user and user.enabled and user.scope and self.fingerprint(user) == row['fingerprint']:
            return user
        return None

    def logout(self, header):
        hashed = self.cookie_hash(header)
        if hashed:
            with self.connect() as db:
                db.execute('DELETE FROM sessions WHERE token_hash=?', (hashed,))

    def manager_rooms(self, actor):
        if actor.role != 'manager':
            raise PermissionError('Cần quyền quản lý tòa nhà')
        return {room.id: room for room in self.rooms.values() if actor.can_access(room)}

    @staticmethod
    def describe(user):
        return {'username': user.name, 'rooms': sorted(user.scope), 'enabled': user.enabled}

    def lecturers(self, actor):
        allowed = self.manager_rooms(actor)
        with self.connect() as db:
            names = set(self.users) | {row['name'] for row in db.execute('SELECT name FROM lecturers')}
            accounts = [self.account(db, name) for name in sorted(names)]
        return {
            'rooms': [{'id': room.id, 'label': room.label, 'building': room.building} for room in allowed.values()],
            'accounts': [self.describe(user) for user in accounts
                         if user and user.role == 'lecturer' and user.scope and user.scope <= allowed.keys()],
        }

    def save_lecturer(self, actor, name, payload, *, create=False):
        allowed = self.manager_rooms(actor)
        if not isinstance(name, str) or not USER_ID.fullmatch(name) or name in ('.', '..'):
            raise ValueError('Tên đăng nhập không hợp lệ')
        rooms = payload.get('rooms')
        if (not isinstance(rooms, list) or not rooms or
                any(not isinstance(room, str) for room in rooms)):
            raise ValueError('Chọn ít nhất một phòng')
        if not set(rooms) <= allowed.keys():
            raise PermissionError('Chỉ được phân công phòng thuộc tòa nhà phụ trách')
        enabled = payload.get('enabled', True)
        if type(enabled) is not bool:
            raise ValueError('Trạng thái tài khoản không hợp lệ')
        password = payload.get('password')
        if password is None and not create:
            hashed = None
        elif isinstance(password, str) and 12 <= len(password) <= 256:
            hashed = password_hash(password)
        else:
            raise ValueError('Mật khẩu cần dài từ 12 đến 256 ký tự')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = self.account(db, name)
            if create and current:
                raise FileExistsError('Tên đăng nhập đã được dùng')
            if not create:
                if current is None:
                    raise LookupError('Không tìm thấy tài khoản')
                if current.role != 'lecturer' or not current.scope or not current.scope <= allowed.keys():
                    raise PermissionError('Tài khoản nằm ngoài phạm vi quản lý')
            user = User(name, 'lecturer', frozenset(rooms), hashed or current.password_hash, enabled)
            db.execute("""
                INSERT INTO lecturers VALUES(?,?,?,?)
                ON CONFLICT(name) DO UPDATE SET rooms=excluded.rooms,
                    password_hash=excluded.password_hash, enabled=excluded.enabled
                """, (name, json.dumps(sorted(user.scope)), user.password_hash, int(enabled)))
            if user != current:
                db.execute('DELETE FROM sessions WHERE username=?', (name,))
        return self.describe(user)

def cookie_name(secure):
    return '__Host-iot_session' if secure else 'iot_session'

def session_cookie(token, age, secure):
    return (f'{cookie_name(secure)}={token}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict'
            + ('; Secure' if secure else ''))

if __name__ == '__main__':
    first = getpass('Mật khẩu: ')
    if not 12 <= len(first) <= 256 or first != getpass('Nhập lại mật khẩu: '):
        raise SystemExit('Mật khẩu cần khớp và dài từ 12 đến 256 ký tự')
    print(password_hash(first))
