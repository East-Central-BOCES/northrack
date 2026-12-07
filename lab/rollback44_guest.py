#!/usr/bin/env python3
"""Boot an unconfigured old Engine on a network separate from the HA lab."""
import grp
import ipaddress
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

import yaml

from engine_upgrade_lab import IMAGES, STATE, network, run


DOMAIN = 'nr-engine-rollback44'
NETWORK = 'nr-engine-rollback44'
BRIDGE = 'nrrollback0'
ADDRESS = '172.31.243.10'
MAC = '52:54:00:ec:44:10'
FQDN = 'ovirt-mgr.ecboces.org'


def main(source):
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the disposable north32 rehearsal hypervisor')
    os.umask(0o077)
    virsh = ('virsh', '-c', 'qemu:///system')
    case = STATE / 'rollback-44'
    if source != case / 'verified-appliance.qcow2' or not source.is_file():
        raise RuntimeError('Expected the verified rollback appliance image')
    if DOMAIN in run(*virsh, 'list', '--all', '--name').stdout.splitlines():
        raise RuntimeError('Rollback guest already exists')
    planned = ipaddress.ip_network('172.31.243.0/24')
    route = run('ip', '-4', 'route', 'show').stdout.splitlines()
    if any(ipaddress.ip_network(line.split()[0], strict=False).overlaps(planned)
           for line in route if line and not line.startswith('default')):
        raise RuntimeError('Rollback subnet overlaps a host route')
    disk = IMAGES / 'rollback44.qcow2'
    seed = IMAGES / 'rollback44-seed.iso'
    if disk.exists() or seed.exists():
        raise RuntimeError('Previous rollback image state exists')
    net = case / 'rollback44-network.xml'
    net.write_text(network(NETWORK, BRIDGE, '172.31.243.1'))
    document = ET.fromstring(net.read_text())
    if document.find('forward') is not None or document.find('ip/dhcp') is not None:
        raise RuntimeError('Unexpected quarantine network configuration')
    rules = '''table inet nr_engine_rollback44 {
  chain input_guard {
    type filter hook input priority -10; policy accept;
    iifname "nrrollback0" ct state established,related accept
    iifname "nrrollback0" counter drop
  }
  chain forward_guard {
    type filter hook forward priority -10; policy accept;
    iifname "nrrollback0" counter drop
    oifname "nrrollback0" counter drop
  }
}
'''
    run('nft', '-c', '-f', '-', input=rules)
    run('nft', '-f', '-', input=rules)
    run(*virsh, 'net-define', str(net))
    run(*virsh, 'net-start', NETWORK)
    run('qemu-img', 'convert', '-f', 'qcow2', '-O', 'qcow2', str(source), str(disk), timeout=1200)
    run('qemu-img', 'check', '-f', 'qcow2', str(disk), timeout=120)
    # Mask the Engine before first boot. Package updates and backup restore
    # happen after the disposable guest's management isolation is verified.
    run('virt-customize', '--no-network', '-a', str(disk),
        '--run-command', 'test ! -e /etc/ovirt-engine/engine.conf.d/10-setup-database.conf && '
        'systemctl mask ovirt-engine.service', timeout=600,
        env={**os.environ, 'LIBGUESTFS_BACKEND': 'direct'})

    cloud = {'hostname': 'ovirt-mgr', 'fqdn': FQDN, 'manage_etc_hosts': False,
             'disable_root': True, 'ssh_pwauth': False,
             'users': [{'name': 'labadmin', 'groups': ['wheel'], 'lock_passwd': True,
                        'sudo': ['ALL=(ALL) NOPASSWD:ALL'], 'shell': '/bin/bash',
                        'ssh_authorized_keys': [(STATE / 'operator.pub').read_text().strip()]}],
             'write_files': [{'path': '/etc/hosts', 'permissions': '0644', 'content':
                              f'127.0.0.1 localhost localhost.localdomain\n::1 localhost\n{ADDRESS} {FQDN} ovirt-mgr\n'},
                             {'path': '/etc/resolv.conf', 'permissions': '0644',
                              'content': '# Isolated Engine rollback rehearsal\n'}]}
    nic = {'version': 2, 'ethernets': {'eth0': {'match': {'macaddress': MAC}, 'set-name': 'eth0',
                                              'dhcp4': False, 'dhcp6': False, 'addresses': [ADDRESS + '/24']}}}
    with tempfile.TemporaryDirectory(dir=case) as temporary:
        staging = Path(temporary)
        (staging / 'user-data').write_text('#cloud-config\n' + yaml.safe_dump(cloud))
        (staging / 'meta-data').write_text('instance-id: nr-engine-rollback44\n')
        (staging / 'network-config').write_text(yaml.safe_dump(nic))
        run('xorriso', '-as', 'mkisofs', '-quiet', '-V', 'cidata', '-J', '-r', '-o', str(seed),
            'user-data', 'meta-data', 'network-config', cwd=staging)
    qemu = grp.getgrnam('qemu').gr_gid
    for artifact, mode in ((disk, 0o660), (seed, 0o440)):
        os.chown(artifact, 0, qemu)
        os.chmod(artifact, mode)
        run('restorecon', str(artifact))
    run('virt-install', '--connect', 'qemu:///system', '--name', DOMAIN, '--memory', '12288',
        '--vcpus', '4', '--cpu', 'host-passthrough', '--import', '--os-variant', 'centos-stream8',
        '--disk', f'path={disk},format=qcow2,bus=virtio', '--disk', f'path={seed},device=cdrom',
        '--network', f'network={NETWORK},model=virtio,mac={MAC}', '--graphics', 'none', '--noautoconsole')


if __name__ == '__main__':
    try:
        main(Path(sys.argv[1]))
    except subprocess.CalledProcessError as error:
        print(error.stderr, file=sys.stderr)
        raise
