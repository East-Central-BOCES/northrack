#!/usr/bin/env python3
"""Cold-copy the credential-free builder onto the isolated restore network."""
import json
import os
from pathlib import Path
import tempfile
import time
import xml.etree.ElementTree as ET

import yaml

from engine_upgrade_lab import IMAGES, STATE, run


DOMAIN = 'nr-engine-restore'
MAC = '52:54:00:ec:45:11'
NETWORK = 'nr-engine-quarantine'


def validate_network(document):
    root = ET.fromstring(document)
    if (root.findtext('name') != NETWORK or root.find('forward') is not None
            or root.find('bridge').get('name') != 'nrequar0'
            or root.find('dns').get('enable') != 'no'
            or root.find('ip').get('address') != '172.31.241.1'
            or root.find('ip/dhcp') is not None):
        raise ValueError('Restore network must be the expected isolated network')


def main():
    if os.geteuid():
        raise SystemExit('Run as root on the disposable rehearsal hypervisor')
    os.umask(0o077)
    os.environ['LIBVIRT_DEFAULT_URI'] = 'qemu:///system'
    if DOMAIN in run('virsh', 'list', '--all', '--name').stdout.splitlines():
        raise SystemExit('Restore VM already exists; inspect rather than replace it')
    disk = IMAGES / 'restore.qcow2'
    if disk.exists() or disk.with_suffix('.partial').exists():
        raise SystemExit('Restore disk already exists; inspect rather than replace it')
    validate_network(run('virsh', 'net-dumpxml', NETWORK).stdout)
    if run('bridge', '-j', 'link', 'show', 'master', 'nrequar0').stdout.strip() not in ('[]', ''):
        raise SystemExit('Quarantine bridge already has attached interfaces')
    guard = run('nft', 'list', 'table', 'inet', 'nr_engine_rehearsal').stdout
    for rule in ('iifname "nrequar0" oifname != "nrequar0"',
                 'oifname "nrequar0" iifname != "nrequar0"',
                 'iifname { "nrebuild0", "nrequar0" } counter'):
        if not any(rule in line and line.rstrip().endswith('drop') for line in guard.splitlines()):
            raise SystemExit('Required quarantine firewall guard is missing')
    ssh = ['ssh', '-i', str(STATE / 'operator'), '-o', 'BatchMode=yes',
           '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=yes',
           '-o', 'UserKnownHostsFile=' + str(STATE / 'known_hosts'),
           'labadmin@172.31.240.10']
    receipt = json.loads(run(*ssh, 'sudo -n cat /var/lib/northrack-engine-builder-installed.json').stdout)
    if receipt['engine'] != '4.5.6-1.el9' or not receipt['engine_service_masked'] or receipt['production_backup_present']:
        raise SystemExit('Credential-free builder installation has not passed')
    # Require the unconfigured Engine and stop at an offline checkpoint.
    run(*ssh, 'sudo -n test ! -e /etc/pki/ovirt-engine/ca.pem && '
        'sudo -n test ! -e /etc/ovirt-engine/engine.conf.d/10-setup-database.conf && '
        'sudo -n cloud-init clean --logs')
    run('virsh', 'shutdown', 'nr-engine-builder')
    deadline = time.monotonic() + 90
    while run('virsh', 'domstate', 'nr-engine-builder').stdout.strip() != 'shut off':
        if time.monotonic() > deadline:
            raise SystemExit('Builder did not shut down; no disk copy attempted')
        time.sleep(2)
    run('qemu-img', 'convert', '-f', 'qcow2', '-O', 'qcow2',
        str(IMAGES / 'builder.qcow2'), str(disk.with_suffix('.partial')))
    disk.with_suffix('.partial').rename(disk)
    import grp
    os.chown(disk, 0, grp.getgrnam('qemu').gr_gid)
    os.chmod(disk, 0o660)
    cloud = {
        'hostname': 'ovirt-mgr', 'fqdn': 'ovirt-mgr.ecboces.org',
        'manage_etc_hosts': False, 'disable_root': True, 'ssh_pwauth': False,
        'users': [{'name': 'labadmin', 'groups': ['wheel'], 'lock_passwd': True,
                   'shell': '/bin/bash', 'sudo': ['ALL=(ALL) NOPASSWD:ALL'],
                   'ssh_authorized_keys': [(STATE / 'operator.pub').read_text().strip()]}],
        'write_files': [
            {'path': '/etc/hosts', 'permissions': '0644', 'content':
             '127.0.0.1 localhost localhost.localdomain\n::1 localhost\n'
             '172.31.241.10 ovirt-mgr.ecboces.org ovirt-mgr\n'},
            {'path': '/etc/resolv.conf', 'permissions': '0644',
             'content': '# Isolated Engine rehearsal: no external DNS\n'},
            {'path': '/etc/sysctl.d/90-rehearsal-isolation.conf', 'permissions': '0644',
             'content': 'net.ipv6.conf.all.accept_ra=0\nnet.ipv6.conf.default.accept_ra=0\n'
                        'net.ipv6.conf.all.autoconf=0\nnet.ipv6.conf.default.autoconf=0\n'},
        ],
        'runcmd': [['sysctl', '--system']],
    }
    networking = {'version': 2, 'ethernets': {'lab0': {
        'match': {'macaddress': MAC}, 'set-name': 'lab0', 'dhcp4': False, 'dhcp6': False,
        'addresses': ['172.31.241.10/24']}}}
    with tempfile.TemporaryDirectory(dir=STATE) as directory:
        staging = Path(directory)
        (staging / 'user-data').write_text('#cloud-config\n' + yaml.safe_dump(cloud))
        (staging / 'meta-data').write_text('instance-id: nr-engine-restore-20261204\n')
        (staging / 'network-config').write_text(yaml.safe_dump(networking))
        seed = IMAGES / 'restore-seed.iso'
        run('xorriso', '-as', 'mkisofs', '-quiet', '-V', 'cidata', '-J', '-r', '-o', str(seed),
            'user-data', 'meta-data', 'network-config', cwd=staging)
    os.chown(seed, 0, grp.getgrnam('qemu').gr_gid)
    os.chmod(seed, 0o440)
    run('restorecon', '-RF', str(IMAGES))
    run('virt-install', '--connect', 'qemu:///system', '--name', DOMAIN, '--memory', '16384',
        '--vcpus', '4', '--cpu', 'host-passthrough', '--import', '--os-variant', 'rocky9',
        '--disk', f'path={disk},format=qcow2,bus=virtio',
        '--disk', f'path={seed},device=cdrom',
        '--network', f'network={NETWORK},model=virtio,mac={MAC}',
        '--graphics', 'none', '--noautoconsole')
    print(json.dumps({'restore_vm': DOMAIN, 'address': '172.31.241.10',
                      'production_backup_present': False,
                      'next_gate': 'Verify guest routes, DNS and blocked production connections before backup copy'}))


if __name__ == '__main__':
    main()
