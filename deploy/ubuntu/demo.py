"""Install the optional demo room on an already provisioned Ubuntu host."""
import json
import os
import secrets
import sys
import subprocess
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from deploy.ubuntu.provision import MQTT_DIR, SITE_DIR, write_once
from backend.access import load_site

SERVICE = 'iot-g11-demo'
CLIENT = Path('/etc/iot-g11-demo')
APP = Path('/opt/iot-g11')
ROOM = dict(id='demo', label='Phòng Demo', building='Tòa A',
            source='simulator', device_id='esp32-sim-demo')
ACL = """user esp32-sim-demo
topic read g11/demo/command
topic write g11/demo/telemetry
topic write g11/demo/ack
"""


def add_room(site):
    for room in site['rooms']:
        if room == ROOM:
            return
        if room['id'] == ROOM['id'] or room['device_id'] == ROOM['device_id']:
            raise ValueError('Demo room or device ID already assigned')
    site['rooms'].append(ROOM.copy())


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def main():
    os.umask(0o077)
    site = SITE_DIR/'site.json'
    acl = MQTT_DIR/'backend.acl'
    passwd = MQTT_DIR/'backend.passwd'
    config = json.loads(site.read_text())
    add_room(config)
    user = ROOM['device_id']
    rules = acl.read_text()
    registered = any(line.startswith(user + ':') for line in passwd.read_text().splitlines())
    if registered != (CLIENT/'mosquitto_pub').exists() or ('user ' + user in rules and not rules.endswith(ACL)):
        raise ValueError('Conflicting demo broker configuration')
    backup = Path(tempfile.mkdtemp(prefix='g11-demo-', dir='/var/backups'))
    print('Backup', backup, flush=True)
    for file in (site, acl, passwd):
        run('cp', '-p', file, backup)
    if subprocess.call(['id', '-u', SERVICE], stdout=subprocess.DEVNULL,
                                                  stderr=subprocess.DEVNULL):
        run('useradd', '--system', '--user-group', '--shell', '/usr/sbin/nologin', SERVICE)
    run('install', '-d', '-g', SERVICE, '-m', '0750', CLIENT)
    with tempfile.TemporaryDirectory(dir=SITE_DIR) as tmp:
        candidate = Path(tmp)/'site.json'
        write_once(candidate, json.dumps(config, ensure_ascii=False, indent=2)+'\n', 'iot-g11', 0o640)
        load_site({'IOT_SITE_CONFIG': str(candidate)})
        if not registered:
            password = secrets.token_urlsafe(24)
            options = f'-u {user}\n-P {password}\n'
            with tempfile.TemporaryDirectory(dir=MQTT_DIR) as work:
                updated = Path(work)/passwd.name
                run('cp', '-p', passwd, updated)
                run(APP/'bin/mosquitto_passwd', updated, user,
                    input=f'{password}\n{password}\n', text=True, capture_output=True)
                run('chown', 'mosquitto:mosquitto', updated)
                updated.chmod(0o400)
                updated.replace(passwd)
            for tool in ('mosquitto_pub', 'mosquitto_sub'):
                write_once(CLIENT/tool, options, SERVICE, 0o640)
        if not rules.endswith(ACL):
            with acl.open('a') as file:
                file.write('\n' + ACL)
        candidate.replace(site)
    here = Path(__file__).resolve().parent
    device = here.parents[1]/'simulator/device.py'
    if device != APP/'simulator/device.py':
        run('install', '-D', '-m', '0644', device, APP/'simulator/device.py')
    run('install', '-m', '0644', here/(SERVICE+'.service'), '/etc/systemd/system/')
    run('systemctl', 'daemon-reload')
    run('systemctl', 'reload', 'iot-g11-mqtt')
    run('systemctl', 'restart', 'iot-g11')
    run('systemctl', 'enable', SERVICE)
    run('systemctl', 'restart', SERVICE)


if __name__ == '__main__':
    main()
