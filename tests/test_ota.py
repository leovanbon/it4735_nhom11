import hashlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from backend import firmware
from backend.access import Room

try:
    from firmware import ota
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    from cryptography.hazmat.primitives import hashes
except ImportError:
    ota = None


class FirmwareEndpoint(unittest.TestCase):
    def test_private_device_download(self):
        device = 'esp32-test'
        rooms = {'room01': Room('room01', 'Lab', 'A', 'hardware', device)}
        token = 'a' * 64
        data = (2).to_bytes(4, 'little') + b'test package'
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/f'{device}.sha256').write_text(hashlib.sha256(token.encode()).hexdigest())
            (root/f'{device}.ota').write_bytes(data)
            for auth, version, status in [('', 1, 404), ('b'*64, 1, 404), (token, 2, 204), (token, 1, 200)]:
                handler = Mock(wfile=io.BytesIO(), headers={'Authorization': 'Bearer ' + auth,
                                                           'X-G11-Release': str(version)})
                firmware.serve(handler, device, rooms, root)
                if status == 404:
                    handler.reply.assert_called_once_with({'error': 'Unavailable'}, 404)
                else:
                    handler.send_response.assert_called_once_with(status)
                self.assertEqual(handler.wfile.getvalue(), data if status == 200 else b'')


@unittest.skipUnless(ota, 'install cryptography to test release packaging')
class SignedPackage(unittest.TestCase):
    def test_release_format(self):
        with TemporaryDirectory() as tmp:
            keys = Path(tmp)/'keys'
            ota.initialize(keys)
            device = 'esp32-test'
            key, marker, config = ota.prepare(keys, device, 2)
            image = b'\xe9' + marker.encode() + b'\0'
            data = ota.package(key, marker, device, 2, image)
            self.assertEqual(data[148:], image)
            self.assertEqual(data[:4], b'\x02\0\0\0')
            self.assertEqual(data[4:52].rstrip(b'\0'), device.encode())
            self.assertEqual(data[52:84], hashlib.sha256(image).digest())
            signature = utils.encode_dss_signature(int.from_bytes(data[84:116], 'big'),
                                                   int.from_bytes(data[116:148], 'big'))
            key.public_key().verify(signature, data[:84], ec.ECDSA(hashes.SHA256()))
            wrong = ota.prepare(keys, device, 3)[1]
            with self.assertRaises(ValueError):
                ota.package(key, wrong, device, 3, image)
