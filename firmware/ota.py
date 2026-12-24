"""Build private ESP32 OTA packages on the release workstation (Python cryptography)."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import secrets
import struct

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

HEADER = struct.Struct('<I48s32s')
SLOT_SIZE = 0x140000  # ESP32 default dual-slot layout


def initialize(directory):
    directory.mkdir(mode=0o700, parents=True)
    key = ec.generate_private_key(ec.SECP256R1())
    (directory/'signing.pem').write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    token = secrets.token_hex(32)
    (directory/'token').write_text(token)
    (directory/'token.sha256').write_text(hashlib.sha256(token.encode()).hexdigest())


def prepare(directory, device, version):
    if not re.fullmatch('[a-zA-Z0-9_-]{1,48}', device) or not 1 <= version < 2**32:
        raise ValueError('Invalid device or release number')
    key = serialization.load_pem_private_key((directory/'signing.pem').read_bytes(), password=None)
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    token = (directory/'token').read_text()
    if not re.fullmatch('[0-9a-f]{64}', token):
        raise ValueError('Invalid download token')
    fingerprint = hashlib.sha256(public + token.encode()).hexdigest()
    marker = f'G11-OTA/{device}/{version}/{fingerprint}'
    config = f'''#pragma once
#define G11_RELEASE {version}U
#define G11_OTA_TARGET "{device}"
#define G11_OTA_MARKER "{marker}"
#define G11_OTA_AUTH "Bearer {token}"
constexpr unsigned char OTA_PUBLIC_KEY[] = {{{','.join(map(str, public))}}};
'''
    return key, marker, config


def package(key, marker, device, version, image):
    if not image.startswith(b'\xe9') or len(image) > SLOT_SIZE or marker.encode()+b'\0' not in image:
        raise ValueError('Wrong target, build, key, token or partition size')
    header = HEADER.pack(version, device.encode(), hashlib.sha256(image).digest())
    signature = key.sign(header, ec.ECDSA(hashes.SHA256()))
    r, s = utils.decode_dss_signature(signature)
    return header + r.to_bytes(32, 'big') + s.to_bytes(32, 'big') + image


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('init')
    for action in ('configure', 'sign'):
        sub = actions.add_parser(action)
        sub.add_argument('device')
        sub.add_argument('version', type=int)
        if action == 'sign':
            sub.add_argument('image', type=Path)
    args = parser.parse_args()
    if args.action == 'init':
        initialize(args.directory)
    else:
        key, marker, config = prepare(args.directory, args.device, args.version)
        if args.action == 'configure':
            target = Path(__file__).parent/'sensor_console/ota_config.h'
            target.write_text(config)
        else:
            data = package(key, marker, args.device, args.version, args.image.read_bytes())
            with (args.directory/f'{args.device}-{args.version}.ota').open('xb') as output:
                output.write(data)
