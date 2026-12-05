#!/usr/bin/env python3
"""Verify the native temporary Engine before giving it the private backup."""
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import socket
import xml.etree.ElementTree as ET

from compatibility_host import ssh
from engine_restore_vm import validate_network
from engine_upgrade_lab import STATE, run


CASE = STATE / 'ha-20261205'
HOST = '172.31.241.24'
MAC = '52:54:00:ec:45:12'
DOMAIN = 'HostedEngineLocal'
SUBNET = ipaddress.IPv4Network('192.168.222.0/24')
LOCK_PATTERN = r'Pause execution until (/tmp/ansible\.[A-Za-z0-9_-]+_he_setup_lock) is removed'


def fixture(command):
    return run(*ssh(HOST, 'sudo -n ' + command), timeout=45).stdout


def guest(address, command, accept=False, data=None):
    intermediate = ssh(HOST, '')[:-2]
    proxy = shlex.join([*intermediate, '-W', '%h:%p', 'labadmin@' + HOST])
    options = ['ssh', '-T', '-i', str(STATE / 'operator'), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
               '-o', 'StrictHostKeyChecking=' + ('accept-new' if accept else 'yes'),
               '-o', 'UserKnownHostsFile=' + str(CASE / 'ha-bootstrap-known-hosts'),
               '-o', 'GlobalKnownHostsFile=/dev/null', '-o', 'ProxyCommand=' + proxy]
    return run(*options, 'rocky@' + address, 'sudo -n /bin/sh -c ' + shlex.quote(command),
               input=data, timeout=60).stdout


def inspect():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the disposable north32 hypervisor')
    os.umask(0o077)
    os.environ['LIBVIRT_DEFAULT_URI'] = 'qemu:///system'
    validate_network(run('virsh', 'net-dumpxml', 'nr-engine-quarantine').stdout)
    outer = ET.fromstring(run('virsh', 'dumpxml', 'nr-compat-el9d').stdout)
    if {nic.find('source').get('network') for nic in outer.findall('./devices/interface')} != {
            'nr-engine-quarantine', 'nr-compat-storage'}:
        raise RuntimeError('Deployment host no longer has the expected isolation')
    lock_result = fixture("grep -Eo '" + LOCK_PATTERN.replace('(', '').replace(')', '') +
                          "' /root/northrack-native-ha/bootstrap.log")
    locks = set(re.findall(LOCK_PATTERN, lock_result))
    if len(locks) != 1:
        raise RuntimeError('Native installer is not at the unique pre-restore pause')
    lock = locks.pop()
    fixture('test -f ' + shlex.quote(lock))
    fixture('test ! -e /root/northrack-native-ha/candidate-456.backup')
    guard = fixture('nft list table inet nr_ha_bootstrap')
    for rule in ('iifname "virbr0"', 'oifname "virbr0"'):
        if not any(rule in line and line.rstrip().endswith('drop') for line in guard.splitlines()):
            raise RuntimeError('Temporary NAT guard is missing')
    network = ET.fromstring(fixture('virsh -r net-dumpxml default'))
    if (network.find('forward').get('mode') != 'nat' or network.find('bridge').get('name') != 'virbr0'
            or network.find('ip').get('address') != '192.168.222.1'):
        raise RuntimeError('Unexpected native temporary network')
    domain = ET.fromstring(fixture('virsh -r dumpxml ' + DOMAIN))
    nics = domain.findall('./devices/interface')
    if (len(nics) != 1 or nics[0].find('source').get('network') != 'default'
            or nics[0].find('mac').get('address') != MAC):
        raise RuntimeError('Unexpected bootstrap guest NIC')
    leases = fixture('virsh -r net-dhcp-leases default --mac ' + MAC)
    addresses = set(re.findall(r'\b192\.168\.222\.\d+(?=/24\b)', leases))
    if len(addresses) != 1:
        raise RuntimeError('Expected one temporary DHCP lease for the Engine MAC')
    address = addresses.pop()
    if ipaddress.IPv4Address(address) not in SUBNET:
        raise RuntimeError('Bootstrap address is outside its temporary subnet')
    probe = f'''import json, socket, subprocess
from pathlib import Path
def cmd(*args):
    return subprocess.check_output(args, text=True).strip()
assert cmd('rpm', '-q', '--qf', '%{{VERSION}}-%{{RELEASE}}', 'ovirt-engine') == '4.5.6-1.el9'
assert socket.gethostname() == 'ovirt-mgr.ecboces.org'
assert socket.gethostbyname('ovirt-mgr.ecboces.org') == {address!r}
assert not Path('/etc/pki/ovirt-engine/ca.pem').exists()
assert not Path('/root/engine_backup').exists()
assert subprocess.run(['systemctl','is-active','--quiet','ovirt-engine']).returncode != 0
interfaces = json.loads(cmd('ip', '-j', 'address'))
data = [interface for interface in interfaces if interface['ifname'] != 'lo']
assert len(data) == 1 and data[0]['address'] == {MAC!r}
assert [item['local'] for item in data[0]['addr_info'] if item['family'] == 'inet'] == [{address!r}]
blocked = []
for host, port in [('10.11.0.150', 443), ('10.10.10.162', 5240), ('10.10.42.33', 24007), ('1.1.1.1', 443)]:
    try:
        with socket.create_connection((host, port), timeout=2):
            pass
    except OSError:
        blocked.append(host)
    else:
        raise RuntimeError('Bootstrap unexpectedly connected to ' + host)
print(json.dumps({{'blocked_destinations': blocked, 'engine_packages': '4.5.6-1.el9'}}))
'''
    result = json.loads(guest(address, 'python3 -', accept=True, data=probe))
    result.update(status='PASS', bootstrap_address=address, phase='before-backup-restore')
    (CASE / 'ha-bootstrap-isolation.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)
    return address, lock


if __name__ == '__main__':
    inspect()
