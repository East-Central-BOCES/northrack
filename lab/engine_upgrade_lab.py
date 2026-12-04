#!/usr/bin/env python3
"""Prepare fresh Engine packages and a separate quarantined restore network."""
import grp
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

import yaml


STATE = Path('/var/lib/northrack-engine-rehearsal')
IMAGES = Path('/var/lib/libvirt/images/nr-engine-rehearsal')
IMAGE_NAME = 'Rocky-9-GenericCloud-Base-9.9-20261112.0.x86_64.qcow2'
IMAGE_SHA = '4f88f4209de50813d8054ab97309e7169a580206a0c4ea04f375d36c4846d50e'
DOMAIN = 'nr-engine-builder'
MAC = '52:54:00:ec:45:10'


def run(*args, **kwargs):
    try:
        return subprocess.run(args, check=True, text=True, capture_output=True, **kwargs)
    except subprocess.CalledProcessError as exc:
        print((exc.stderr or exc.stdout or '')[-4000:], flush=True)
        raise


def sha256(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def network(name, bridge, address, nat=False):
    root = ET.Element('network')
    ET.SubElement(root, 'name').text = name
    if nat:
        ET.SubElement(root, 'forward', mode='nat')
    ET.SubElement(root, 'bridge', name=bridge, stp='on', delay='0')
    ET.SubElement(root, 'dns', enable='no')
    ET.SubElement(root, 'ip', address=address, netmask='255.255.255.0')
    return ET.tostring(root, encoding='unicode')


def main():
    if os.geteuid():
        raise SystemExit('Run as root on the disposable rehearsal hypervisor')
    routes = json.loads(run('ip', '-j', '-4', 'route').stdout)
    for route in routes:
        destination = route.get('dst', 'default')
        if destination == 'default':
            continue
        current = ipaddress.ip_network(destination, strict=False)
        if any(current.overlaps(ipaddress.ip_network(net)) for net in ('172.31.240.0/24', '172.31.241.0/24')):
            raise SystemExit('Rehearsal address space already has a route; inspect before retrying')
    domains = run('virsh', '--connect', 'qemu:///system', 'list', '--all', '--name').stdout.splitlines()
    if DOMAIN in domains or STATE.exists() or IMAGES.exists():
        raise SystemExit('Rehearsal resources already exist; inspect the saved state before retrying')
    existing_networks = run('virsh', '--connect', 'qemu:///system', 'net-list', '--all', '--name').stdout.splitlines()
    if set(existing_networks) & {'nr-engine-build', 'nr-engine-quarantine'}:
        raise SystemExit('Rehearsal network name already exists')
    if subprocess.run(['nft', 'list', 'table', 'inet', 'nr_engine_rehearsal'],
                      capture_output=True).returncode == 0:
        raise SystemExit('Rehearsal firewall table already exists')

    os.umask(0o077)
    STATE.mkdir(mode=0o700)
    IMAGES.mkdir(mode=0o750)
    os.chown(IMAGES, 0, grp.getgrnam('qemu').gr_gid)
    os.chmod(IMAGES, 0o750)
    key = STATE / 'operator'
    run('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key))
    public_key = key.with_suffix('.pub').read_text().strip()

    guard = '''table inet nr_engine_rehearsal {
  chain input_guard {
    type filter hook input priority -10; policy accept;
    iifname { "nrebuild0", "nrequar0" } ct state established,related accept
    iifname { "nrebuild0", "nrequar0" } counter drop
  }
  chain forward_guard {
    type filter hook forward priority -10; policy accept;
    iifname "nrequar0" oifname != "nrequar0" counter drop
    oifname "nrequar0" iifname != "nrequar0" counter drop
    iifname "nrebuild0" meta nfproto ipv6 counter drop
    iifname "nrebuild0" ip daddr { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16, 198.18.0.0/15, 224.0.0.0/4, 240.0.0.0/4 } counter drop
  }
}
'''
    firewall = STATE / 'isolation.nft'
    firewall.write_text(guard)
    run('nft', '-c', '-f', str(firewall))
    run('nft', '-f', str(firewall))
    for name, bridge, address, nat in (
            ('nr-engine-build', 'nrebuild0', '172.31.240.1', True),
            ('nr-engine-quarantine', 'nrequar0', '172.31.241.1', False)):
        document = network(name, bridge, address, nat)
        path = STATE / (name + '.xml')
        path.write_text(document)
        run('virsh', '--connect', 'qemu:///system', 'net-define', str(path))
        run('virsh', '--connect', 'qemu:///system', 'net-start', name)

    print('Rehearsal networks and isolation guard installed. Downloading the pinned Rocky image.', flush=True)

    base = IMAGES / IMAGE_NAME
    temporary = base.with_suffix('.partial')
    run('curl', '--proto', '=https', '--proto-redir', '=https', '--fail', '--location',
        '--retry', '2', '--connect-timeout', '15', '--max-time', '1800',
        '--output', str(temporary), 'https://dl.rockylinux.org/pub/rocky/9/images/x86_64/' + IMAGE_NAME)
    if sha256(temporary) != IMAGE_SHA:
        raise SystemExit('Rocky cloud image checksum mismatch; VM was not created')
    temporary.rename(base)
    print('Rocky cloud image checksum verified. Preparing fresh builder VM.', flush=True)
    os.chmod(base, 0o440)
    os.chown(base, 0, grp.getgrnam('qemu').gr_gid)
    disk = IMAGES / 'builder.qcow2'
    run('qemu-img', 'create', '-f', 'qcow2', '-F', 'qcow2', '-b', str(base), str(disk), '100G')
    os.chown(disk, 0, grp.getgrnam('qemu').gr_gid)
    os.chmod(disk, 0o660)

    cloud = {
        'hostname': 'engine-builder', 'fqdn': 'engine-builder.rehearsal.test',
        'manage_etc_hosts': True, 'disable_root': True, 'ssh_pwauth': False,
        'users': [{'name': 'labadmin', 'groups': ['wheel'], 'lock_passwd': True,
                   'shell': '/bin/bash', 'sudo': ['ALL=(ALL) NOPASSWD:ALL'],
                   'ssh_authorized_keys': [public_key]}],
        'write_files': [{'path': '/etc/ssh/sshd_config.d/00-rehearsal.conf',
                         'permissions': '0644', 'content': 'PasswordAuthentication no\nPermitRootLogin no\n'}],
    }
    networking = {'version': 2, 'ethernets': {'lab0': {
        'match': {'macaddress': MAC}, 'set-name': 'lab0', 'dhcp4': False, 'dhcp6': False,
        'addresses': ['172.31.240.10/24'], 'routes': [{'to': '0.0.0.0/0', 'via': '172.31.240.1'}],
        'nameservers': {'addresses': ['1.1.1.1', '9.9.9.9']}}}}
    with tempfile.TemporaryDirectory(dir=STATE) as directory:
        staging = Path(directory)
        (staging / 'user-data').write_text('#cloud-config\n' + yaml.safe_dump(cloud))
        (staging / 'meta-data').write_text('instance-id: nr-engine-builder-20261204\n')
        (staging / 'network-config').write_text(yaml.safe_dump(networking))
        seed = IMAGES / 'builder-seed.iso'
        run('xorriso', '-as', 'mkisofs', '-quiet', '-V', 'cidata', '-J', '-r', '-o', str(seed),
            'user-data', 'meta-data', 'network-config', cwd=staging)
    os.chmod(seed, 0o440)
    os.chown(seed, 0, grp.getgrnam('qemu').gr_gid)
    run('restorecon', '-RF', str(IMAGES))
    # Restored Engine credentials are never placed in this connected builder.
    run('virt-install', '--connect', 'qemu:///system', '--name', DOMAIN, '--memory', '16384',
        '--vcpus', '4', '--cpu', 'host-passthrough', '--import', '--os-variant', 'rocky9',
        '--disk', f'path={disk},format=qcow2,bus=virtio',
        '--disk', f'path={seed},device=cdrom',
        '--network', f'network=nr-engine-build,model=virtio,mac={MAC}',
        '--graphics', 'none', '--noautoconsole')
    result = {'builder': DOMAIN, 'address': '172.31.240.10', 'user': 'labadmin',
              'operator_key': str(key), 'image_sha256': IMAGE_SHA,
              'quarantine_network': 'nr-engine-quarantine', 'quarantine_forwarding': False,
              'production_backup_present': False}
    (STATE / 'environment.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
