import unittest

from deploy.ubuntu.demo import add_room, ROOM


class DemoRoomTest(unittest.TestCase):
    def test_repeat_install_keeps_hardware_and_users(self):
        physical = dict(id='room01', device_id='esp32-room01-01', source='hardware')
        site = dict(rooms=[physical.copy()], users={'teacher': {'rooms': ['room01']}})
        add_room(site)
        add_room(site)
        self.assertEqual(site['rooms'], [physical, ROOM])
        self.assertEqual(site['users']['teacher']['rooms'], ['room01'])

    def test_conflicting_identity_is_rejected(self):
        for field in ('id', 'device_id'):
            existing = dict(id='other', device_id='other', source='hardware')
            existing[field] = ROOM[field]
            with self.assertRaises(ValueError):
                add_room(dict(rooms=[existing]))
