#!/usr/bin/env python3
"""Use the known-good VDSM definition for the disposable old Engine recovery."""
import ast
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import xml.etree.ElementTree as ET


VMID = 'd5819af3-3013-4e66-80f9-0ecbd07874ac'
DOMAIN = '2159376c-36e8-4a7d-a4d5-c0b9de62785b'
VOLUME = '37b23dbc-e937-4c33-ac43-38e2eacf2033'
MAC = '52:54:00:ec:83:10'
PRIVATE = Path('/root/nr-fullha-old')
URI = 'qemu:///system?authfile=/etc/ovirt-hosted-engine/virsh_auth.conf'


def command(*args):
    return subprocess.check_output(args, universal_newlines=True, timeout=90).strip()


def known_good_definition():
    expected = {}
    for path in Path('/var/log/vdsm').glob('vdsm.log*'):
        opener = gzip.open if path.suffix == '.gz' else open
        with opener(str(path), 'rt', errors='replace') as stream:
            for line in stream:
                if '2026-12-07 17:16:10' not in line or VMID not in line or ' START create(vmParams=' not in line:
                    continue
                match = re.search(r'create\(vmParams=(\{.+\})\) from=', line)
                if match is None:
                    continue
                xml = ast.literal_eval(match.group(1)).get('xml')
                if xml:
                    expected[hashlib.sha256(xml.encode()).hexdigest()] = xml
    if len(expected) != 1:
        raise RuntimeError('Expected one complete known-good VDSM XML definition')
    digest, xml = next(iter(expected.items()))
    root = ET.fromstring(xml)
    if (root.findtext('uuid') != VMID or root.findtext('name') != 'HostedEngine'
            or VOLUME not in xml or DOMAIN not in xml or
            len(root.findall('./devices/interface')) != 1
            or root.find('./devices/interface/mac').get('address') != MAC):
        raise RuntimeError('Known-good definition does not match the original VM, disk, and NIC')
    return digest, xml


def main():
    if (os.geteuid() or socket.gethostname() != 'nr-fullha-el8-21.rehearsal.test'
            or Path('/sys/class/net/eth0/address').read_text().strip() != '52:54:00:ec:83:21'
            or command('ip', '-4', 'route', 'show', 'default')):
        raise RuntimeError('Expected the isolated original HA host')
    os.umask(0o077)
    conf = Path('/etc/ovirt-hosted-engine/hosted-engine.conf').read_text().splitlines()
    if 'vmid=' + VMID not in conf or 'sdUUID=' + DOMAIN not in conf:
        raise RuntimeError('Original hosted Engine configuration changed')
    if command('virsh', '-c', URI, 'list', '--all', '--name'):
        raise RuntimeError('Expected the old Engine to be fully powered off')
    if 's hosted-engine:1:/run/vdsm/storage/' + DOMAIN not in command('sanlock', 'client', 'status'):
        raise RuntimeError('Original HA lockspace is absent')
    digest, xml = known_good_definition()
    command('hosted-engine', '--set-maintenance', '--mode=global')
    if json.loads(command('hosted-engine', '--vm-status', '--json')).get('global_maintenance') is not True:
        raise RuntimeError('Expected global maintenance during the manual recovery')
    if command('virsh', '-c', URI, 'list', '--all', '--name'):
        raise RuntimeError('A VM appeared during recovery preparation')
    fallback = PRIVATE / 'original-known-good-recovery.vm.conf'
    with fallback.open('x') as output:
        output.write('vmId=' + VMID + '\nxmlBase64=' + base64.b64encode(xml.encode()).decode() + '\n')
    print(json.dumps({'recovery_vm': VMID, 'recovery_domain': DOMAIN, 'xml_sha256': digest}), flush=True)
    print(command('hosted-engine', '--vm-start', '--vm-conf=' + str(fallback)), flush=True)
    command('hosted-engine', '--set-maintenance', '--mode=none')
    print('Manual recovery submitted with the original Gluster lease and VM identity', flush=True)


if __name__ == '__main__':
    main()
