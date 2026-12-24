"""Persist device commands and report their MQTT delivery status."""
import json
import subprocess
import uuid

from common import publish

ACK_SECONDS = 5


def queue_command(db, room, kind, value, now, actor=None):
    cmd = {'id': uuid.uuid4().hex, 'type': kind, 'value': value,
           'expires_at': now+ACK_SECONDS, 'target': room.device_id}
    if actor:
        cmd['actor'] = actor
    db.execute('INSERT INTO commands VALUES(?,?,?,?,NULL)',
               (cmd['id'], now, json.dumps(cmd), 'pending'))
    if kind == 'schedule':
        db.execute('INSERT INTO schedule_commands VALUES (?,?,?)', (room.source, value['revision'], cmd['id']))
    return cmd


def deliver(store, room, cmd):
    try:
        publish('command', {key: value for key, value in cmd.items() if key != 'actor'}, room.id)
        return True
    except (OSError, subprocess.SubprocessError):
        with store.connection(room) as db:
            db.execute("UPDATE commands SET status='send_failed' WHERE id=? AND status='pending'", (cmd['id'],))
        return False


def _command_status(row, now):
    result = dict(row)
    if result['status'] == 'pending' and now >= result['created'] + ACK_SECONDS:
        result['status'] = 'timeout'
    return result


def sync_status(db, room, now):
    row = db.execute("""
        SELECT commands.* FROM schedule_commands JOIN commands USING(id)
        WHERE source=? AND json_extract(payload, '$.target')=? ORDER BY revision DESC LIMIT 1
        """, (room.source, room.device_id)).fetchone()
    if row is None:
        return None
    result = _command_status(row, now)
    result['value'] = json.loads(result.pop('payload'))['value']
    return result


def recent_commands(db, room, user, now):
    cmds = [_command_status(r, now) for r in db.execute("""
        SELECT * FROM commands WHERE coalesce(json_extract(payload, '$.target'), 'esp32-sim-01')=?
        AND json_extract(payload, '$.type')!='schedule' ORDER BY created DESC LIMIT 10
        """, (room.device_id,))]
    for cmd in cmds:
        if user.role != 'manager':
            value = json.loads(cmd['payload'])
            if value.get('actor') != user.name:
                value.pop('actor', None)
                cmd['payload'] = json.dumps(value)
    return cmds
