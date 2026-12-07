"""Guard the package-provided restore hook on the replacement bootstrap VM."""
import json
import os
from pathlib import Path
import socket
import subprocess


PRIVATE = Path('/root/nr-fullha-conversion')


def isolation():
    if os.geteuid() or socket.gethostname() != 'ovirt-mgr.ecboces.org':
        raise RuntimeError('Expected the quarantined replacement bootstrap Engine')
    if subprocess.check_output(['rpm', '-q', '--qf', '%{VERSION}-%{RELEASE}', 'ovirt-engine'],
                               text=True) != '4.5.6-1.el9':
        raise RuntimeError('Expected the replacement Engine build')
    data = json.loads(subprocess.check_output(['ip', '-j', 'address'], text=True))
    nic = [item for item in data if item['ifname'] != 'lo']
    if len(nic) != 1 or nic[0]['address'] != '52:54:00:ec:93:10':
        raise RuntimeError('Unexpected replacement NIC')
    ipv4 = [item['local'] for item in nic[0]['addr_info'] if item['family'] == 'inet']
    if (len(ipv4) != 1 or not ipv4[0].startswith('192.168.222.')
            or socket.gethostbyname('ovirt-mgr.ecboces.org') != ipv4[0]):
        raise RuntimeError('Expected the bootstrap-only address')
    for target, port in [('10.11.0.150', 443), ('10.10.10.162', 5240),
                         ('10.10.42.33', 24007), ('172.31.241.10', 443), ('1.1.1.1', 443)]:
        try:
            with socket.create_connection((target, port), timeout=2):
                raise RuntimeError('Connection escaped replacement isolation: ' + target)
        except OSError:
            pass
