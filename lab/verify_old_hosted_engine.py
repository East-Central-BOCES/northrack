#!/usr/bin/env python3
"""Verify the new isolated native 4.4 Engine before taking a fresh backup."""
import hashlib
import json
import os
import shlex
import socket
import subprocess
import time

from engine_upgrade_lab import STATE, run
from start_old_hosted_engine import FIRST, PRIVATE, UNIT
from stage_old_hosted_engine_hosts import CASE, ENGINE, PREFIX, fixture, isolation, remote


def guest(command):
    proof = json.loads((CASE / 'old-bootstrap-isolation.json').read_text())
    if proof.get('status') != 'PASS' or proof.get('version') != '4.4.8.6-1.el8':
        raise RuntimeError('Old bootstrap isolation has not passed')
    jump = remote(FIRST, '')[:-2]
    jump.remove('-n')
    proxy = shlex.join([*jump, '-W', '%h:%p', 'labadmin@' + PREFIX + str(FIRST)])
    return ['ssh', '-n', '-T', '-i', str(STATE / 'operator'), '-o', 'ConnectTimeout=7',
            '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=3',
            '-o', 'HostKeyAlias=' + proof['bootstrap_address'],
            '-o', 'UserKnownHostsFile=' + str(CASE / 'old-bootstrap-known-hosts'),
            '-o', 'ProxyCommand=' + proxy,
            '-o', 'GlobalKnownHostsFile=/dev/null', 'root@' + ENGINE, command]


def wait():
    for _ in range(90):
        status = fixture(FIRST, 'systemctl show ' + UNIT + ' -p Result --value')
        if (CASE / 'old-bootstrap-isolation.json').exists():
            try:
                reply = subprocess.run(guest('cat /etc/pki/ovirt-engine/ca.pem'),
                                       capture_output=True, text=True, timeout=30)
                if reply.returncode == 0 and reply.stdout.startswith('-----BEGIN CERTIFICATE-----\n'):
                    agent = json.loads(fixture(FIRST, 'hosted-engine --vm-status --json'))
                    live = [entry for entry in agent.values() if isinstance(entry, dict)
                            and entry.get('engine-status', {}).get('vm') == 'up'
                            and entry['engine-status'].get('health') == 'good'
                            and entry.get('conf_on_shared_storage') and entry.get('live-data')]
                    if agent.get('global_maintenance') is False and len(live) == 1:
                        return reply.stdout, inspect(reply.stdout)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError):
                pass
        resumed = fixture(FIRST, 'systemctl show nr-fullha-finalize-old -p Result --value')
        if status != 'success' and resumed != 'success':
            raise RuntimeError('Native setup failed before original Engine acceptance')
        time.sleep(8)
    raise RuntimeError('Original hosted Engine did not reach authenticated readiness')


def inspect(ca):
    argv = ['ssh', '-T', '-i', str(STATE / 'operator'),
            '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'GlobalKnownHostsFile=/dev/null',
            '-o', 'UserKnownHostsFile=' + str(CASE / 'known_hosts'),
            'labadmin@172.31.243.21', 'sudo -n install -m 0600 /dev/stdin ' + PRIVATE + '/old-engine-ca.pem']
    run(*argv, input=ca, timeout=25)
    code = '''import hashlib, json, socket
from pathlib import Path
import ovirtsdk4
p=Path('/root/nr-fullha-old')
assert socket.gethostbyname('ovirt-mgr.ecboces.org') == '172.31.243.10'
with ovirtsdk4.Connection(url='https://ovirt-mgr.ecboces.org/ovirt-engine/api',
                          username='admin@internal', password=(p/'admin').read_text().strip(),
                          ca_file=str(p/'old-engine-ca.pem'), timeout=20) as conn:
    api=conn.system_service()
    version=api.get().product_info.version.full_version
    assert version == '4.4.8.6-1.el8'
    vm=[v for v in api.vms_service().list(search='name=HostedEngine') if v.name == 'HostedEngine']
    domain=[d for d in api.storage_domains_service().list(search='name=nr-fullha-old') if d.name == 'nr-fullha-old']
    hosts=api.hosts_service().list()
    assert len(vm) == 1 and vm[0].status.value == 'up'
    assert len(domain) == 1 and domain[0].storage.type.value == 'glusterfs'
    assert [h.name for h in hosts if h.status.value == 'up'] == ['nr-fullha-el8-21']
    print(json.dumps({'status':'PASS','engine_version':version,'vm_id':vm[0].id,
                      'storage_id':domain[0].id, 'host_id':vm[0].host.id,
                      'ca_sha256':hashlib.sha256((p/'old-engine-ca.pem').read_bytes()).hexdigest()}))
'''
    reply = fixture(FIRST, '/usr/bin/python3 -c ' + shlex.quote(code))
    return json.loads(reply)


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the isolated north32 lab')
    os.umask(0o077)
    isolation()
    ca, record = wait()
    if record['ca_sha256'] != hashlib.sha256(ca.encode()).hexdigest():
        raise RuntimeError('Original Engine CA transfer failed')
    (CASE / 'old-engine-ca.pem').write_text(ca)
    (CASE / 'old-engine-ready.json').write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps(record), flush=True)


if __name__ == '__main__':
    main()
