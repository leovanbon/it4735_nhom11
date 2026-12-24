import tempfile
import unittest
from pathlib import Path

from backend.access import Room, Sessions, User, cookie_name, password_hash, session_cookie


class ManagedAccountsTests(unittest.TestCase):
    def test_sessions_persist_and_are_revoked_by_account_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory)/'accounts.sqlite'
            first = Room('room01', 'P101', 'A', 'hardware', 'esp-a101')
            second = Room('room02', 'P102', 'A', 'hardware', 'esp-a102')
            outside = Room('room03', 'P201', 'B', 'hardware', 'esp-b201')
            rooms = {room.id: room for room in (first, second, outside)}
            manager = User('manager', 'manager', frozenset({'A'}), password_hash('manager-secret'))
            external = User('external', 'lecturer', frozenset({'room03'}), password_hash('external-secret'))
            users = {user.name: user for user in (manager, external)}
            sessions = Sessions(users, rooms, database, secure=True)
            credentials = {'rooms': ['room01'], 'password': 'temporary-password'}
            sessions.save_lecturer(manager, 'lecturer@lab', credentials, create=True)
            token = sessions.login('127.0.0.1', 'lecturer@lab', credentials['password'])
            self.assertIsNotNone(token)
            header = cookie_name(True)+'='+token
            self.assertIn('Secure', session_cookie(token, 100, True))

            reopened = Sessions(users, rooms, database, secure=True)
            lecturer = reopened.authenticate(header)
            self.assertTrue(lecturer.can_access(first))
            self.assertFalse(lecturer.can_access(second))
            self.assertEqual([entry['username'] for entry in reopened.lecturers(manager)['accounts']], ['lecturer@lab'])
            with self.assertRaises(PermissionError):
                reopened.lecturers(lecturer)
            with self.assertRaises(PermissionError):
                reopened.save_lecturer(manager, 'external', credentials)
            with self.assertRaises(PermissionError):
                reopened.save_lecturer(manager, 'lecturer@lab', {**credentials, 'rooms': ['room03']})

            reopened.save_lecturer(manager, 'lecturer@lab', {'rooms': ['room02'], 'password': 'replacement-password'})
            self.assertIsNone(reopened.authenticate(header))
            self.assertIsNone(reopened.login('127.0.0.1', 'lecturer@lab', credentials['password']))
            token = reopened.login('127.0.0.1', 'lecturer@lab', 'replacement-password')
            self.assertTrue(reopened.authenticate(cookie_name(True)+'='+token).can_access(second))
            reopened.save_lecturer(manager, 'lecturer@lab', {'rooms': ['room02'], 'enabled': False})
            self.assertIsNone(reopened.authenticate(cookie_name(True)+'='+token))
            self.assertIsNone(reopened.login('127.0.0.1', 'lecturer@lab', 'replacement-password'))
