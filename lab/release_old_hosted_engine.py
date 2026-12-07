#!/usr/bin/env python3
"""Verify the old native bootstrap in quarantine before releasing Engine setup."""
import ipaddress
import json
import os
import re
import shlex
import socket
import subprocess
import time
import xml.etree.ElementTree as ET

from engine_upgrade_lab import STATE, run
from start_old_hosted_engine import FIRST, MAC, PRIVATE, UNIT
from stage_old_hosted_engine_hosts import CASE, PREFIX, fixture, isolation, remote


LOCK = r'Pause execution until (/tmp/ansible\.[A-Za-z0-9_-]+_he_setup_lock) is removed'
SUBNET = ipaddress.ip_network('192.168.222.0/24')


def bootstrap_address(host=FIRST, mac=MAC, table='nr_fullha_bootstrap'):
    domain = ET.fromstring(fixture(host, 'virsh -c qemu:///system -r dumpxml HostedEngineLocal'))
    nic = domain.findall('./devices/interface')
    if (len(nic) != 1 or nic[0].find('source').get('network') != 'default'
            or nic[0].find('mac').get('address') != mac):
        raise RuntimeError('Unexpected bootstrap NIC')
    net = ET.fromstring(fixture(host, 'virsh -c qemu:///system -r net-dumpxml default'))
    if (net.find('forward').get('mode') != 'nat' or net.find('bridge').get('name') != 'virbr0'
            or net.find('ip').get('address') != str(SUBNET.network_address + 1)):
        raise RuntimeError('Unexpected bootstrap network')
    filter_rules = fixture(host, 'nft list table inet ' + table).splitlines()
    for pattern in ('iifname "virbr0"', 'oifname "virbr0"'):
        if not any(pattern in rule and rule.rstrip().endswith('drop') for rule in filter_rules):
            raise RuntimeError('The nested NAT forwarding guard is missing')
    leases = fixture(host, 'virsh -c qemu:///system -r net-dhcp-leases default --mac ' + mac)
    ips = set(re.findall(r'\b192\.168\.222\.\d+(?=/24)', leases))
    if len(ips) != 1:
        raise RuntimeError('Expected one lease for the bootstrap NIC')
    address = ips.pop()
    if ipaddress.ip_address(address) not in SUBNET:
        raise RuntimeError('Unexpected bootstrap address')
    return address


def guest(address, code, host=FIRST):
    jump = remote(host, '')[:-2]
    jump.remove('-n')
    proxy = shlex.join([*jump, '-W', '%h:%p', 'labadmin@' + PREFIX + str(host)])
    user = 'root' if host == FIRST else 'rocky'
    python = '/usr/libexec/platform-python -' if host == FIRST else 'sudo -n /usr/bin/python3 -'
    return run('ssh', '-T', '-i', str(STATE / 'operator'), '-o', 'ConnectTimeout=8',
               '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=accept-new',
               '-o', 'UserKnownHostsFile=' + str(CASE / f'{"old" if host == FIRST else "new"}-bootstrap-known-hosts'),
               '-o', 'GlobalKnownHostsFile=/dev/null', '-o', 'ProxyCommand=' + proxy,
               user + '@' + address, python, input=code, timeout=45).stdout


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise RuntimeError('Expected the isolated hypervisor')
    os.umask(0o077)
    isolation()
    for _ in range(180):
        probe = subprocess.run(remote(FIRST, 'test -f ' + PRIVATE + '/bootstrap.log'),
                               capture_output=True, timeout=10)
        if probe.returncode == 0:
            log = fixture(FIRST, f"grep -Eo 'Pause execution until /tmp/ansible\\.[A-Za-z0-9_-]+_he_setup_lock is removed' {PRIVATE}/bootstrap.log || true")
            matches = set(re.findall(LOCK, log))
            if len(matches) == 1:
                lock = next(iter(matches))
                present = subprocess.run(remote(FIRST, 'test -f ' + shlex.quote(lock)),
                                         capture_output=True, timeout=10)
                if present.returncode == 0:
                    break
            if fixture(FIRST, f'systemctl show {UNIT} -p Result --value') != 'success':
                raise RuntimeError('Native installer failed before isolation was validated')
        else:
            if run('systemctl', 'show', 'nr-fullha-old-bootstrap', '-p', 'Result', '--value').stdout.strip() != 'success':
                raise RuntimeError('Could not stage native installer')
        time.sleep(10)
    else:
        raise RuntimeError('Legacy native installer did not reach the pre-setup pause')
    fixture(FIRST, 'test -f ' + shlex.quote(lock))
    address = bootstrap_address()
    code = f'''import json, socket, subprocess
from pathlib import Path
def command(*args):
    return subprocess.check_output(args, universal_newlines=True).strip()
assert command('rpm', '-q', '--qf', '%{{VERSION}}-%{{RELEASE}}', 'ovirt-engine') == '4.4.8.6-1.el8'
assert socket.gethostname() == 'ovirt-mgr.ecboces.org'
assert not Path('/etc/pki/ovirt-engine/ca.pem').exists()
assert not Path('/root/engine_backup').exists()
assert subprocess.run(['systemctl', 'is-active', '--quiet', 'ovirt-engine']).returncode != 0
nics = [nic for nic in json.loads(command('ip', '-j', 'address')) if nic['ifname'] != 'lo']
assert len(nics) == 1 and nics[0]['address'] == {MAC!r}
assert [ip['local'] for ip in nics[0]['addr_info'] if ip['family'] == 'inet'] == [{address!r}]
for host, port in [('10.11.0.150', 443), ('10.10.10.162', 5240), ('10.10.42.33', 24007),
                   ('172.31.241.10', 443), ('1.1.1.1', 443)]:
    try:
        with socket.create_connection((host, port), timeout=2):
            raise RuntimeError('Unexpected connection outside the rehearsal: ' + host)
    except OSError:
        continue
print(json.dumps({{'status': 'PASS', 'version': '4.4.8.6-1.el8', 'setup_unconfigured': True,
                   'external_connections_blocked': True, 'bootstrap_address': {address!r}}}))
'''
    result = json.loads(guest(address, code))
    (CASE / 'old-bootstrap-isolation.json').write_text(json.dumps(result, indent=2) + '\n')
    fixture(FIRST, 'ip -4 rule del priority 22000')
    fixture(FIRST, 'rm -- ' + shlex.quote(lock))
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
