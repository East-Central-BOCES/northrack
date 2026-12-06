#!/usr/bin/env python3
"""Exercise native HA by gracefully shutting down the isolated active host."""
import hashlib
import json
import os
from pathlib import Path
import socket
import tempfile
import time
import xml.etree.ElementTree as ET

from cold_engine_recovery import witness
from compatibility_host import ssh
from engine_restore_vm import validate_network
from engine_upgrade_lab import STATE, run


CASE = STATE / 'ha-20261205'
PRIMARY = 'nr-compat-el9d'
SECONDARY = 'nr-compat-el9b'
CA_SHA = 'ab8e17304b8182c3669eb08e1379fc53251217595a60183bedaca7dbe989d7ea'


def fixture(node, command, timeout=30):
    ip = {'el9b': '172.31.241.22', 'el9d': '172.31.241.24'}[node]
    return run(*ssh(ip, 'sudo -n ' + command), timeout=timeout).stdout.strip()


def agents():
    content = json.loads(fixture('el9b', 'hosted-engine --vm-status --json'))
    if content.get('global_maintenance') is not False:
        raise RuntimeError('Expected global maintenance to be off')
    return {value['hostname'].split('.')[0]: value for value in content.values()
            if isinstance(value, dict) and 'engine-status' in value}


def healthy(entry):
    return (entry.get('live-data') is True and entry.get('conf_on_shared_storage') is True
            and entry['engine-status']['vm'] == 'up' and entry['engine-status']['health'] == 'good')


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the disposable north32 lab')
    os.umask(0o077)
    os.environ['LIBVIRT_DEFAULT_URI'] = 'qemu:///system'
    validate_network(run('virsh', 'net-dumpxml', 'nr-engine-quarantine').stdout)
    receipt = CASE / 'native-ha-failover.json'
    if receipt.exists() or run('virsh', 'domstate', 'nr-engine-restore').stdout.strip() != 'shut off':
        raise RuntimeError('Inspect prior state before running this exercise')
    for host in (PRIMARY, SECONDARY):
        domain = ET.fromstring(run('virsh', 'dumpxml', host).stdout)
        interfaces = {nic.find('source').get('network') for nic in domain.findall('./devices/interface')}
        if interfaces != {'nr-engine-quarantine', 'nr-compat-storage'}:
            raise RuntimeError(f'Unexpected VM networks on {host}')
    first = json.loads(fixture('el9d', 'python3 /root/northrack-native-ha/native_ha_acceptance.py status', 60))
    if (first['hosted_engine']['status'] != 'up' or first['workload']['status'] != 'up'
            or first['ha_storage']['status'] != 'active'
            or not all(h['status'] == 'up' for h in first['hosts'].values())
            or not first['hosts'][PRIMARY]['ha_configured'] or not first['hosts'][SECONDARY]['ha_configured']):
        raise RuntimeError('Expected healthy API, storage and both configured HA hosts')
    initial = agents()
    if (set(initial) != {'el9b', 'el9d'} or not healthy(initial['el9d'])
            or initial['el9b']['engine-status']['vm'] == 'up'
            or not initial['el9b'].get('live-data') or initial['el9b']['score'] <= 0):
        raise RuntimeError('The second host is not ready to take over the shared Engine')
    uri = 'qemu:///system?authfile=/etc/ovirt-hosted-engine/virsh_auth.conf'
    if fixture('el9d', f"virsh -c '{uri}' list --name").splitlines() != ['HostedEngine']:
        raise RuntimeError('The target must host only the disposable Engine')
    baseline = witness()
    ca = fixture('el9d', 'cat /root/northrack-native-ha/expected-engine-ca.pem') + '\n'
    if hashlib.sha256(ca.encode()).hexdigest() != CA_SHA:
        raise RuntimeError('CA identity mismatch')

    started = time.monotonic()
    with tempfile.TemporaryDirectory(dir=CASE) as temporary:
        ca_file = Path(temporary) / 'ca.pem'
        ca_file.write_text(ca)
        run('virsh', 'shutdown', PRIMARY)
        try:
            for _ in range(60):
                if run('virsh', 'domstate', PRIMARY).stdout.strip() == 'shut off':
                    break
                time.sleep(3)
            else:
                raise RuntimeError('Primary did not power down gracefully')
            during = witness()
            deadline = time.monotonic() + 600
            while time.monotonic() < deadline:
                new = agents().get('el9b', {})
                if healthy(new):
                    break
                time.sleep(8)
            else:
                raise RuntimeError('The peer did not report a healthy Engine before deadline')
            code = run('curl', '--max-time', '15', '--cacert', str(ca_file), '--resolve',
                       'ovirt-mgr.ecboces.org:443:172.31.241.10', '-fsS', '-o', '/dev/null',
                       '-w', '%{http_code}', 'https://ovirt-mgr.ecboces.org/ovirt-engine/services/health').stdout
            if code != '200' or run('virsh', 'domstate', PRIMARY).stdout.strip() != 'shut off':
                raise RuntimeError('Shared Engine health or primary-off verification failed')
            result = {'status': 'PASS', 'method': 'graceful-host-shutdown', 'from': PRIMARY, 'to': SECONDARY,
                      'elapsed_seconds': round(time.monotonic() - started, 1), 'https_health': 200,
                      'primary_off_during_validation': True, 'workload_before': baseline,
                      'workload_during': during, 'workload_after': witness()}
        finally:
            if run('virsh', 'domstate', PRIMARY).stdout.strip() == 'shut off':
                run('virsh', 'start', PRIMARY)
    receipt.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
