#!/usr/bin/env python3
"""Create offline disposable EL9 compatibility hosts beside the restored Engine."""
import argparse
import grp
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

import yaml
from engine_upgrade_lab import STATE, IMAGES, IMAGE_NAME, IMAGE_SHA, run, sha256
from engine_restore_vm import validate_network

MANIFEST = '3752793e6745b1ada9cc092831934556f0cfd65338dcf40d2b70ec87270a6edd'
SOURCE = '2bda4e4bfe1fba2a2e5691b4960d4282c7fd731f'
NODES = {'el9a': 21, 'el9b': 22, 'el9c': 23, 'el9d': 24}


def ssh(address, command, accept=False):
    return ['ssh', '-i', str(STATE / 'operator'), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6',
            '-o', 'StrictHostKeyChecking=' + ('accept-new' if accept else 'yes'),
            '-o', 'UserKnownHostsFile=' + str(STATE / 'known_hosts'), 'labadmin@' + address, command]


def cloud(name, key):
    number = NODES[name]
    mac = f'52:54:00:ec:46:{number:02x}'
    user = {'hostname': name, 'fqdn': name + '.rehearsal.test', 'manage_etc_hosts': False,
            'disable_root': True, 'ssh_pwauth': False,
            'users': [{'name': 'labadmin', 'groups': ['wheel'], 'lock_passwd': True, 'shell': '/bin/bash',
                       'sudo': ['ALL=(ALL) NOPASSWD:ALL'], 'ssh_authorized_keys': [key]}],
            'write_files': [
                {'path': '/etc/hosts', 'permissions': '0644', 'content':
                 '127.0.0.1 localhost\n::1 localhost\n172.31.241.10 ovirt-mgr.ecboces.org ovirt-mgr\n'
                 '172.31.241.21 el9a.rehearsal.test el9a\n172.31.241.22 el9b.rehearsal.test el9b\n'
                 '172.31.241.23 el9c.rehearsal.test el9c\n'
                 '172.31.241.24 el9d.rehearsal.test el9d\n'},
                {'path': '/etc/resolv.conf', 'permissions': '0644', 'content': '# Offline compatibility lab\n'},
                {'path': '/etc/ssh/sshd_config.d/00-compat.conf', 'permissions': '0644',
                 'content': 'PasswordAuthentication no\nPermitRootLogin no\n'},
                {'path': '/etc/chrony.conf', 'permissions': '0644', 'content':
                 'server 172.31.241.1 iburst\nmakestep 1.0 3\nrtcsync\ndriftfile /var/lib/chrony/drift\n'},
                {'path': '/etc/sysctl.d/90-rehearsal.conf', 'permissions': '0644', 'content':
                 'net.ipv6.conf.all.accept_ra=0\nnet.ipv6.conf.default.accept_ra=0\nnet.ipv6.conf.all.autoconf=0\nnet.ipv6.conf.default.autoconf=0\n'},
            ], 'runcmd': [['sysctl', '--system'], ['systemctl', 'restart', 'chronyd']]}
    network = {'version': 2, 'ethernets': {
        'eth0': {'match': {'macaddress': mac}, 'set-name': 'eth0', 'dhcp4': False, 'dhcp6': False,
                 'addresses': [f'172.31.241.{number}/24']},
        'eth1': {'match': {'macaddress': f'52:54:00:ec:47:{number:02x}'}, 'set-name': 'eth1',
                 'dhcp4': False, 'dhcp6': False, 'mtu': 9000}},
        'vlans': {'storage106': {'id': 106, 'link': 'eth1', 'mtu': 9000,
                                  'addresses': [f'172.31.242.{number}/24']}}}
    return user, network


def create(name):
    number = NODES[name]
    domain = 'nr-compat-' + name
    validate_network(run('virsh', 'net-dumpxml', 'nr-engine-quarantine').stdout)
    run('nft', 'list', 'table', 'inet', 'nr_engine_rehearsal')
    if domain in run('virsh', 'list', '--all', '--name').stdout.splitlines():
        raise RuntimeError('VM already exists; inspect rather than replace it')
    directory = IMAGES / domain
    if directory.exists():
        raise RuntimeError('Fixture image directory already exists')
    base = IMAGES / IMAGE_NAME
    if sha256(base) != IMAGE_SHA:
        raise RuntimeError('Base image checksum mismatch')
    directory.mkdir(mode=0o750)
    os.chown(directory, 0, grp.getgrnam('qemu').gr_gid)
    os.chmod(directory, 0o750)
    disks = []
    for label, size in [('os', '100G'), ('hdd', '20G'), ('ssd', '20G')]:
        disk = directory / (label + '.qcow2')
        args = ['qemu-img', 'create', '-f', 'qcow2']
        if label == 'os':
            args += ['-F', 'qcow2', '-b', str(base)]
        run(*args, str(disk), size)
        os.chown(disk, 0, grp.getgrnam('qemu').gr_gid)
        os.chmod(disk, 0o660)
        disks += ['--disk', f'path={disk},format=qcow2,bus=virtio,serial=nrcompat-{name}-{label}']
    user, network = cloud(name, (STATE / 'operator.pub').read_text().strip())
    seed = directory / 'seed.iso'
    with tempfile.TemporaryDirectory(dir=STATE) as temporary:
        p = Path(temporary)
        (p / 'user-data').write_text('#cloud-config\n' + yaml.safe_dump(user))
        (p / 'meta-data').write_text('instance-id: nr-compat-' + name + '-20261204\n')
        (p / 'network-config').write_text(yaml.safe_dump(network))
        run('xorriso', '-as', 'mkisofs', '-quiet', '-V', 'cidata', '-J', '-r', '-o', str(seed),
            'user-data', 'meta-data', 'network-config', cwd=p)
    os.chown(seed, 0, grp.getgrnam('qemu').gr_gid)
    os.chmod(seed, 0o440)
    run('restorecon', '-RF', str(directory))
    run('virt-install', '--connect', 'qemu:///system', '--name', domain, '--memory', '12288', '--vcpus', '4',
        '--cpu', 'host-passthrough', '--import', '--os-variant', 'rocky9', *disks,
        '--disk', f'path={seed},device=cdrom',
        '--network', f'network=nr-engine-quarantine,model=virtio,mac=52:54:00:ec:46:{number:02x}',
        '--network', f'network=nr-compat-storage,model=virtio,mac=52:54:00:ec:47:{number:02x}',
        '--graphics', 'none', '--noautoconsole')


def prepare(name):
    address = f'172.31.241.{NODES[name]}'
    xml = ET.fromstring(run('virsh', 'dumpxml', 'nr-compat-' + name).stdout)
    networks = {n.find('source').get('network') for n in xml.findall('devices/interface')}
    if networks != {'nr-engine-quarantine', 'nr-compat-storage'}:
        raise RuntimeError('Fixture has an unexpected network attachment')
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        result = subprocess.run(ssh(address, 'sudo -n true', accept=True), capture_output=True)
        if result.returncode == 0:
            break
        time.sleep(5)
    else:
        raise RuntimeError('Fixture SSH did not become ready')
    run(*ssh(address, 'sudo -n timeout 120 cloud-init status --wait'))
    run(*ssh(address, 'sudo -n install -d /opt/northrack-compat /var/lib/northrack /etc/northrack'))
    for source, command in (
            (['tar', '-C', '/var/lib/northrack', '-cf', '-', 'rpms-' + MANIFEST],
             'sudo -n tar -xf - -C /var/lib/northrack'),
            (['cat', str(STATE / 'compat-code.tar')], 'sudo -n tar -xf - -C /opt/northrack-compat'),
            (['cat', str(STATE / 'compat-tools.tar')], 'sudo -n tar -xf - -C /opt/northrack-compat'),
            (['cat', str(STATE / 'engine-enrollment.pub')], 'sudo -n tee /etc/northrack/lab-engine.pub >/dev/null')):
        producer = subprocess.Popen(source, stdout=subprocess.PIPE)
        try:
            subprocess.run(ssh(address, command), stdin=producer.stdout, check=True)
        finally:
            producer.stdout.close()
        if producer.wait():
            raise RuntimeError('Fixture source transfer failed')
    if name == 'el9d':
        # The retained compatibility source archive predates the HA fixture.
        # Replace only its lab bootstrap helper, leaving promoted provisioning intact.
        helper = Path(__file__).with_name('prepare_compat_host.py')
        run(*ssh(address, 'sudo -n tee /opt/northrack-compat/lab/prepare_compat_host.py >/dev/null'),
            input=helper.read_text())
    run(*ssh(address, 'sudo -n python3 /opt/northrack-compat/lab/prepare_compat_host.py ' + shlex.quote(name)))
    result = run(*ssh(address, 'sudo -n cat /var/lib/northrack/compatibility-ready.json'))
    (STATE / (name + '-ready.json')).write_text(result.stdout)
    print(result.stdout, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['create', 'prepare'])
    parser.add_argument('name', choices=NODES)
    args = parser.parse_args()
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the disposable north32 rehearsal hypervisor')
    os.environ['LIBVIRT_DEFAULT_URI'] = 'qemu:///system'
    os.umask(0o077)
    {'create': create, 'prepare': prepare}[args.action](args.name)
