"""Read-only endpoint for per-device packages staged by a VPS operator."""
import hashlib
import hmac
from pathlib import Path
import re
import shutil

DIRECTORY = Path('/etc/iot-g11/firmware')


def serve(handler, device, rooms, directory=DIRECTORY):
    auth = handler.headers.get('Authorization', '')
    version = handler.headers.get('X-G11-Release', '')
    if (not re.fullmatch(r'Bearer [a-f0-9]{64}', auth)
            or not re.fullmatch(r'[0-9]{1,10}', version)
            or not any(r.source == 'hardware' and r.device_id == device for r in rooms.values())):
        return handler.reply({'error': 'Unavailable'}, 404)
    try:
        expected = (directory/f'{device}.sha256').read_bytes().strip()
        actual = hashlib.sha256(auth[7:].encode()).hexdigest().encode()
        if not hmac.compare_digest(expected, actual):
            return handler.reply({'error': 'Unavailable'}, 404)
        with (directory/f'{device}.ota').open('rb') as package:
            release = int.from_bytes(package.read(4), 'little')
            if release <= int(version):
                handler.send_response(204)
                handler.send_header('Cache-Control', 'no-store')
                handler.end_headers()
                return
            size = package.seek(0, 2)
            package.seek(0)
            handler.send_response(200)
            handler.send_header('Cache-Control', 'no-store')
            handler.send_header('Content-Type', 'application/octet-stream')
            handler.send_header('Content-Length', str(size))
            handler.end_headers()
            shutil.copyfileobj(package, handler.wfile)
    except FileNotFoundError:
        return handler.reply({'error': 'Unavailable'}, 404)
