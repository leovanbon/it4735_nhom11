import grp
import json
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.access import password_hash

SITE_DIR = Path('/etc/iot-g11')
MQTT_DIR = Path('/etc/mosquitto/iot-g11')
DEVICE = 'esp32-room01-01'
ROOM = 'room01'
DOMAIN = 'iot.handsomeinformaticsclub.xyz'

def write_once(path, data, group='root', mode=0o600):
    if path.exists():
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.chown(temporary, 0, grp.getgrnam(group).gr_gid)
            os.chmod(temporary, mode)
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

def create_password_file(path, username, password):
    if path.exists():
        return
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        candidate = Path(directory)/'passwd'
        subprocess.run(['/opt/iot-g11/bin/mosquitto_passwd', '-c', str(candidate), username],
                       input=f'{password}\n{password}\n', text=True, check=True, capture_output=True)
        write_once(path, candidate.read_text(), 'mosquitto', 0o640)

def main():
    bootstrap = SITE_DIR/'bootstrap.json'
    write_once(bootstrap, json.dumps({
        'manager': {'username': 'quanly', 'password': secrets.token_urlsafe(24)},
        'lecturer': {'username': 'giangvien', 'password': secrets.token_urlsafe(24)},
        'device': {'username': DEVICE, 'password': secrets.token_urlsafe(24), 'room_id': ROOM,
                   'device_id': DEVICE, 'uri': f'wss://{DOMAIN}/mqtt'},
        'broker_backend': secrets.token_urlsafe(32),
    }, ensure_ascii=False, indent=2)+'\n')
    seed = json.loads(bootstrap.read_text())
    manager, lecturer = seed['manager'], seed['lecturer']
    site = {
        'rooms': [{'id': ROOM, 'label': 'Phòng 101', 'building': 'Tòa A', 'source': 'hardware',
                   'device_id': DEVICE}],
        'users': {
            manager['username']: {'role': 'manager', 'buildings': ['Tòa A'],
                                  'password_hash': password_hash(manager['password'])},
            lecturer['username']: {'role': 'lecturer', 'rooms': [ROOM],
                                   'password_hash': password_hash(lecturer['password'])},
        },
    }
    write_once(SITE_DIR/'site.json', json.dumps(site, ensure_ascii=False, indent=2)+'\n', 'iot-g11', 0o640)
    backend_password = seed['broker_backend']
    create_password_file(MQTT_DIR/'backend.passwd', 'backend', backend_password)
    create_password_file(MQTT_DIR/'devices.passwd', DEVICE, seed['device']['password'])
    options = f'-u backend\n-P {backend_password}\n'
    for utility in ('mosquitto_pub', 'mosquitto_sub'):
        write_once(SITE_DIR/'mqtt-client'/utility, options, 'iot-g11', 0o640)
    write_once(MQTT_DIR/'backend.acl', """user backend
topic read g11/+/telemetry
topic read g11/+/ack
topic write g11/+/command
""", 'mosquitto', 0o640)
    write_once(MQTT_DIR/'devices.acl', f"""user {DEVICE}
topic write g11/{ROOM}/telemetry
topic write g11/{ROOM}/ack
topic read g11/{ROOM}/command
""", 'mosquitto', 0o640)

if __name__ == '__main__':
    os.umask(0o077)
    main()
