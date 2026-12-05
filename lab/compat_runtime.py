"""Shared guards and transport for the isolated compatibility workload tests."""
import json
import os
import socket
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from restore_engine_backup import PRIVATE, isolation

EL9 = {'el9a': 21, 'el9b': 22, 'el9c': 23}
STATE = PRIVATE / 'compat-workload'
DC_NAME = 'nr-compat-workload'
CLUSTER_NAME = 'nr-compat-workload'
VOLUME = 'nr-compat-vm'


def storage_peers_healthy(content, expected):
    root = ET.fromstring(content)
    peers = root.findall('./peerStatus/peer')
    aliases = {p.findtext('hostname') for p in peers}
    aliases.update(h.text for p in peers for h in p.findall('./hostnames/hostname'))
    return bool(expected) and root.findtext('opRet') == '0' and len(peers) == len(expected) and expected.issubset(aliases) and all(
        p.findtext('connected') == '1' and p.findtext('state') == '3' for p in peers)


def guard():
    if os.geteuid():
        raise SystemExit('Run as root inside the isolated Engine')
    os.umask(0o077)
    isolation()
    if subprocess.check_output(['rpm', '-q', '--qf', '%{VERSION}-%{RELEASE}', 'ovirt-engine'], text=True) != '4.5.6-1.el9':
        raise SystemExit('Unexpected candidate Engine build')
    STATE.mkdir(mode=0o700, exist_ok=True)


def connect():
    import ovirtsdk4
    return ovirtsdk4.Connection(url='https://ovirt-mgr.ecboces.org/ovirt-engine/api', username='admin@internal',
        password=(PRIVATE / 'clone-admin-password').read_text().strip(),
        ca_file='/etc/pki/ovirt-engine/ca.pem', timeout=120)


def ssh(name, command, accept=False, stdin=None):
    if name not in EL9 or socket.gethostbyname(name + '.rehearsal.test') != '172.31.241.' + str(EL9[name]):
        raise RuntimeError('Unexpected compatibility host address')
    argv = ['ssh', '-T', '-i', '/etc/pki/ovirt-engine/keys/engine_id_rsa',
            '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
            '-o', 'StrictHostKeyChecking=' + ('accept-new' if accept else 'yes'),
            '-o', 'UserKnownHostsFile=' + str(PRIVATE / 'compat-known-hosts')]
    if stdin is None:
        argv.append('-n')
    result = subprocess.run([*argv, 'root@' + name + '.rehearsal.test', command],
                            input=stdin, text=True, capture_output=True, timeout=180)
    if result.returncode:
        raise RuntimeError('Fixture ' + name + ' command failed: ' + (result.stderr or result.stdout)[-1800:])
    return result


def save(name, value):
    path = STATE / name
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def wait(read, predicate, label, seconds=180):
    import time
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = read()
        if predicate(value):
            return value
        time.sleep(3)
    raise RuntimeError('Bounded wait expired: ' + label)
