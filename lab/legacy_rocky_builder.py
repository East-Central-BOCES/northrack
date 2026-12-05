#!/usr/bin/env python3
"""Create a credential-free Rocky 8.4 package builder, never a restored Engine."""
import grp
import json
import os
from pathlib import Path
import socket
import tempfile
import xml.etree.ElementTree as ET

import yaml
from engine_upgrade_lab import STATE, IMAGES, run, sha256

NAME = 'Rocky-8-GenericCloud-8.4-20210620.0.x86_64.qcow2'
SHA = '9f1d55a3b8672b1bb08cc9318c12a75fcf3b9152fd63f021c92fe6272ba97bcb'
BASE_URL = 'https://dl.rockylinux.org/vault/rocky/8.4/images/'
DOMAIN = 'nr-compat-el8-builder'


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the disposable north32 rehearsal hypervisor')
    os.environ['LIBVIRT_DEFAULT_URI'] = 'qemu:///system'
    os.umask(0o077)
    network = ET.fromstring(run('virsh', 'net-dumpxml', 'nr-engine-build').stdout)
    if (network.find('forward').get('mode') != 'nat' or network.find('bridge').get('name') != 'nrebuild0'
            or network.find('ip').get('address') != '172.31.240.1'):
        raise SystemExit('Unexpected credential-free builder network')
    guard = run('nft', 'list', 'table', 'inet', 'nr_engine_rehearsal').stdout
    if not any('iifname "nrebuild0" ip daddr' in line and line.rstrip().endswith('drop')
               for line in guard.splitlines()):
        raise SystemExit('Builder private-destination guard is missing')
    directory = IMAGES / DOMAIN
    if directory.exists() or DOMAIN in run('virsh', 'list', '--all', '--name').stdout.splitlines():
        raise SystemExit('Legacy builder already exists; inspect before retrying')
    base = IMAGES / NAME
    if not base.exists():
        checksum = run('curl', '--proto', '=https', '--fail', '--location', '--silent', '--show-error',
                       '--connect-timeout', '15', '--max-time', '60', BASE_URL + 'CHECKSUM').stdout
        if checksum.strip() != f'SHA256 ({NAME}) = {SHA}':
            raise SystemExit('Published Rocky image checksum differs from the reviewed image')
        partial = base.with_suffix('.partial')
        run('curl', '--proto', '=https', '--proto-redir', '=https', '--fail', '--location',
            '--retry', '2', '--connect-timeout', '15', '--max-time', '1200', '--silent', '--show-error',
            '--max-filesize', '2147483648', '--output', str(partial), BASE_URL + NAME)
        if sha256(partial) != SHA:
            raise SystemExit('Rocky 8.4 image checksum mismatch')
        partial.rename(base)
    if sha256(base) != SHA:
        raise SystemExit('Retained Rocky 8.4 image checksum mismatch')
    qemu = grp.getgrnam('qemu').gr_gid
    os.chown(base, 0, qemu)
    os.chmod(base, 0o440)
    directory.mkdir(mode=0o750)
    os.chown(directory, 0, qemu)
    os.chmod(directory, 0o750)
    disk = directory / 'os.qcow2'
    run('qemu-img', 'create', '-f', 'qcow2', '-F', 'qcow2', '-b', str(base), str(disk), '100G')
    os.chown(disk, 0, qemu)
    os.chmod(disk, 0o660)
    user = {'hostname': 'el8-builder', 'fqdn': 'el8-builder.rehearsal.test',
            'disable_root': True, 'ssh_pwauth': False,
            'users': [{'name': 'labadmin', 'groups': ['wheel'], 'lock_passwd': True,
                       'shell': '/bin/bash', 'sudo': ['ALL=(ALL) NOPASSWD:ALL'],
                       'ssh_authorized_keys': [(STATE / 'operator.pub').read_text().strip()]}],
            'write_files': [{'path': '/etc/sysctl.d/90-rehearsal.conf', 'permissions': '0644',
                             'content': 'net.ipv6.conf.all.accept_ra=0\nnet.ipv6.conf.default.accept_ra=0\n'
                                        'net.ipv6.conf.all.autoconf=0\nnet.ipv6.conf.default.autoconf=0\n'}],
            'runcmd': [['sysctl', '--system']]}
    networking = {'version': 2, 'ethernets': {'eth0': {
        'match': {'macaddress': '52:54:00:ec:48:31'}, 'set-name': 'eth0',
        'dhcp4': False, 'dhcp6': False, 'addresses': ['172.31.240.31/24'],
        'gateway4': '172.31.240.1', 'nameservers': {'addresses': ['1.1.1.1']}}}}
    seed = directory / 'seed.iso'
    with tempfile.TemporaryDirectory(dir=STATE) as temporary:
        p = Path(temporary)
        (p / 'user-data').write_text('#cloud-config\n' + yaml.safe_dump(user))
        (p / 'meta-data').write_text('instance-id: nr-compat-el8-builder-20261204\n')
        (p / 'network-config').write_text(yaml.safe_dump(networking))
        run('xorriso', '-as', 'mkisofs', '-quiet', '-V', 'cidata', '-J', '-r', '-o', str(seed),
            'user-data', 'meta-data', 'network-config', cwd=p)
    os.chown(seed, 0, qemu)
    os.chmod(seed, 0o440)
    run('restorecon', '-RF', str(directory), str(base))
    run('virt-install', '--connect', 'qemu:///system', '--name', DOMAIN, '--memory', '8192',
        '--vcpus', '4', '--cpu', 'host-passthrough', '--import', '--os-variant', 'rocky8',
        '--disk', f'path={disk},format=qcow2,bus=virtio,serial=nrcompat-el8-builder-os',
        '--disk', f'path={seed},device=cdrom', '--network',
        'network=nr-engine-build,model=virtio,mac=52:54:00:ec:48:31',
        '--graphics', 'none', '--noautoconsole')
    result = {'stage': 'legacy-builder-created', 'domain': DOMAIN, 'address': '172.31.240.31',
              'image_sha256': SHA, 'image_checksum_source': BASE_URL + 'CHECKSUM',
              'image_checksum_via_https': True, 'image_checksum_pgp_verified': False,
              'production_credentials_present': False, 'engine_coexistence_proven': False}
    (STATE / 'legacy-rocky-builder.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
