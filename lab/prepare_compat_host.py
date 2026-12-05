#!/usr/bin/env python3
"""Prepare only blank virtual fixture disks, then run promoted provisioning."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

MANIFEST = '3752793e6745b1ada9cc092831934556f0cfd65338dcf40d2b70ec87270a6edd'
ROOT = Path('/opt/northrack-compat')
CACHE = Path('/var/lib/northrack/rpms-' + MANIFEST)


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def main(name):
    number = {'el9a': 21, 'el9b': 22, 'el9c': 23, 'el9d': 24}[name]
    if (os.geteuid() or socket.gethostname().split('.')[0] != name
            or Path('/sys/class/net/eth0/address').read_text().strip() != f'52:54:00:ec:46:{number:02x}'
            or output('systemd-detect-virt', '--vm') != 'kvm'):
        raise SystemExit('Restricted to the disposable compatibility fixture')
    if json.loads(output('ip', '-j', '-4', 'route', 'show', 'default')):
        raise SystemExit('Fixture must have no default route')
    run('python3', str(ROOT / 'tools/accepted_set.py'), str(CACHE), MANIFEST, 'host')
    manifest = json.loads((CACHE / 'manifest.json').read_text())
    for key in manifest['keys']:
        run('rpmkeys', '--import', str(CACHE / 'keys' / key['filename']))
    Path('/etc/yum.repos.d/northrack-accepted.repo').write_text(
        '[northrack-accepted]\nname=Accepted compatibility fixture packages\n'
        f'baseurl=file://{CACHE}/rpms\nenabled=0\ngpgcheck=1\nskip_if_unavailable=0\n')
    run('dnf', '-y', '--disablerepo=*', '--enablerepo=northrack-accepted',
        '--setopt=install_weak_deps=False', 'install', 'parted', 'xfsprogs')
    # Validate both disposable disk identities before changing either disk.
    disks = []
    for label in ('hdd', 'ssd'):
        disk = Path(f'/dev/disk/by-id/virtio-nrcompat-{name}-{label}').resolve(strict=True)
        tree = json.loads(output('lsblk', '-J', '-p', '-o', 'NAME,TYPE,FSTYPE,MOUNTPOINTS', str(disk)))['blockdevices'][0]
        if tree['type'] != 'disk' or tree.get('fstype') or any(tree.get('mountpoints') or []):
            raise SystemExit('Data fixture disk is not an unused whole disk')
        children = tree.get('children', [])
        if children and (len(children) != 1 or children[0].get('fstype') != 'xfs'):
            raise SystemExit('Unrecognized existing fixture disk contents')
        disks.append((disk, label, children))
    for disk, label, children in disks:
        if not children:
            run('sfdisk', '--wipe', 'always', str(disk), input='label: gpt\nstart=2048, type=L\n')
            run('blockdev', '--rereadpt', str(disk))
            run('udevadm', 'settle')
            run('mkfs.xfs', '-f', str(disk) + '1')
        partition = str(disk) + '1'
        mount = '/storage/' + label + '1'
        Path(mount).mkdir(parents=True, exist_ok=True)
        uuid = output('blkid', '-s', 'UUID', '-o', 'value', partition)
        if not any(line.split()[1:2] == [mount] for line in Path('/etc/fstab').read_text().splitlines()):
            with Path('/etc/fstab').open('a') as stream:
                stream.write(f'UUID={uuid} {mount} xfs defaults,noatime 0 0\n')
        if subprocess.run(['findmnt', '-n', '--mountpoint', mount], stdout=subprocess.DEVNULL).returncode:
            run('mount', mount)
        if output('findmnt', '-n', '--mountpoint', mount, '-o', 'UUID') != uuid:
            raise SystemExit('Fixture mount does not match the expected virtual data disk')
    parent_profile = output('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', 'eth1')
    run('nmcli', 'connection', 'modify', 'uuid', parent_profile, '802-3-ethernet.mtu', '9000',
        'connection.autoconnect', 'yes', 'ipv4.method', 'disabled', 'ipv6.method', 'disabled')
    run('nmcli', 'device', 'reapply', 'eth1')
    if subprocess.run(['ip', 'link', 'show', 'storage106'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        run('nmcli', 'connection', 'add', 'type', 'vlan', 'con-name', 'storage106', 'ifname', 'storage106',
            'dev', 'eth1', 'id', '106', 'ipv4.method', 'manual', 'ipv4.addresses', f'172.31.242.{number}/24',
            'ipv4.never-default', 'yes', 'ipv6.method', 'disabled', '802-3-ethernet.mtu', '9000',
            'connection.autoconnect', 'yes')
        run('nmcli', 'connection', 'up', 'storage106')
    config = json.loads(output('python3', str(ROOT / 'tools/discover_host.py')))
    config.update(engine_address='172.31.241.10', engine_public_key=Path('/etc/northrack/lab-engine.pub').read_text().strip())
    path = Path('/etc/northrack/host.json')
    path.write_text(json.dumps(config, indent=2) + '\n')
    run('bash', str(ROOT / 'provision.sh'), '--config', str(path), '--rpm-set', str(CACHE), '--manifest-sha256', MANIFEST)
    run('chronyc', 'burst', '4/4')
    run('chronyc', 'waitsync', '30', '0.5', '0', '1')
    run('python3', str(ROOT / 'tools/check_host.py'), str(path))
    # Engine enrollment is also constrained to this verified local set.
    repos = Path('/etc/yum.repos.d')
    saved = Path('/var/lib/northrack/repositories-before-enrollment')
    if saved.exists():
        raise SystemExit('Enrollment repository state already exists; inspect before retrying')
    repos.rename(saved)
    repos.mkdir(mode=0o755)
    (repos / 'compat-accepted.repo').write_text(
        '[northrack-accepted]\nname=Accepted compatibility fixture packages\n'
        f'baseurl=file://{CACHE}/rpms\nenabled=1\ngpgcheck=1\nskip_if_unavailable=0\n')
    status = {'status': 'PASS', 'stage': 'host-ready-before-enrollment', 'name': name,
              'vdsm': output('rpm', '-q', 'vdsm'), 'manifest_sha256': MANIFEST,
              'source_commit': '2bda4e4bfe1fba2a2e5691b4960d4282c7fd731f',
              'fixture_storage_only': True, 'provisioning_format_enabled': False}
    Path('/var/lib/northrack/compatibility-ready.json').write_text(json.dumps(status, indent=2) + '\n')
    print(json.dumps(status))


if __name__ == '__main__':
    main(sys.argv[1])
